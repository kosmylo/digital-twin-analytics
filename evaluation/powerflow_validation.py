"""Physical checks of the digital twin's power-flow service.

Five subcommands, each writing one JSON report:

network-report  Properties of the network file: voltage levels, line types and
                ratings, generator and load elements per energy category, the
                slack connection and the stored voltage limits.
allocation      Sensitivity of the hourly snapshot to the nodal allocation of
                the measured totals. The reference adapter allocates total load
                equally over the loads and each generation category equally over
                its elements; this command repeats each hour with random
                participation factors (Dirichlet samples around equal shares)
                and, optionally, with participation factors you supply, and
                reports how bus voltages, line loadings, violation counts and,
                with --n1, the N-1 security outcome change.
crosscheck      Independent solution of the same operating points: the
                pandapower network is exported to MATPOWER format and solved by
                PYPOWER, a separate implementation of MATPOWER's Newton-Raphson
                power flow; bus voltages, angles and branch flows are compared.
reference       The same cross-check on public IEEE test systems.
balance         System-level closure: the slack (external grid) injection of
                the model at each hour against the measured net imports from the
                cross-border flow table, and the model's losses.

Hours come from the measurement database (run inside the application
container, --source db) or from a CSV of measured totals (--source csv, one row
per hour: timestamp, total_load and the generation categories of
actual_generation_per_type). Examples:

    docker compose exec django_app python evaluation/powerflow_validation.py network-report \\
        --out evaluation/results/pf_network_report.json
    docker compose exec django_app python evaluation/powerflow_validation.py allocation \\
        --start 2026-01-02 --end 2026-01-09 --hour-step 3 --samples 20 --alpha 2 --n1 \\
        --out evaluation/results/pf_allocation.json
    docker compose exec django_app python evaluation/powerflow_validation.py crosscheck \\
        --start 2026-01-02 --end 2026-01-09 --out evaluation/results/pf_crosscheck.json
    python evaluation/powerflow_validation.py reference --out evaluation/results/pf_reference.json
    docker compose exec django_app python evaluation/powerflow_validation.py balance \\
        --start 2026-01-02 --end 2026-01-31 --out evaluation/results/pf_balance.json

The N-1 rule (--loading-limit, --voltage-limits, --islanding, --contingencies)
defaults to the rule that labelled the security classifier's training data:
the base case and every outage of a line (the slack connection excluded) or of
a generator of net.gen must converge with line loading at most 100% and every
bus voltage within 0.9 to 1.1 per unit; elements left without a result by an
outage are skipped.
"""

import argparse
import copy
import json
import math
import os
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
warnings.filterwarnings("ignore")

import pandapower as pp  # noqa: E402

from scenario_simulation.utils import ENERGY_CATEGORY_COLUMN, classify_generators, map_generators, map_loads  # noqa: E402

SLACK_LINE_NAME = "Slack-to-Bus"


def solve(net) -> bool:
    try:
        pp.runpp(net)
        return bool(net.converged)
    except Exception:
        return False


def _within_limits(net, loading_limit: float, vlim: Optional[Tuple[float, float]], islanding: str) -> Tuple[bool, str]:
    """The security check of one solved case: the highest line loading (the
    slack connection excluded) and the lowest and highest bus voltage against
    the limits. With islanding=ignore, buses or lines left without a result by
    an outage (NaN) are skipped, as pandas' max and min do; with
    islanding=insecure they make the case insecure."""
    ld = net.res_line.loc[net.line["name"].astype(str) != SLACK_LINE_NAME, "loading_percent"].to_numpy(dtype=float)
    vm = net.res_bus["vm_pu"].to_numpy(dtype=float)
    if islanding == "insecure" and (np.isnan(ld).any() or np.isnan(vm).any()):
        return False, "islanded"
    if np.isfinite(ld).any() and np.nanmax(ld) > loading_limit:
        return False, "overload"
    if vlim is None:
        lo = net.bus["min_vm_pu"].to_numpy(dtype=float) if "min_vm_pu" in net.bus.columns else np.full(len(vm), 0.9)
        hi = net.bus["max_vm_pu"].to_numpy(dtype=float) if "max_vm_pu" in net.bus.columns else np.full(len(vm), 1.1)
    else:
        lo, hi = np.full(len(vm), vlim[0]), np.full(len(vm), vlim[1])
    finite = np.isfinite(vm)
    if (finite & ((vm < lo) | (vm > hi))).any():
        return False, "voltage"
    return True, ""


def n1_screen(net, loading_limit: float = 100.0, vlim: Optional[Tuple[float, float]] = (0.9, 1.1),
              islanding: str = "ignore", contingencies: Tuple[str, ...] = ("lines", "gens")) -> Dict[str, Any]:
    """N-1 security label of an operating point, by the rule that labelled the
    security classifier's training data in the authors' earlier work: the base
    case must converge and be within the limits; then every line except the
    slack connection, and every generator of net.gen, is taken out in turn, and
    each case must converge and be within the limits. The first failing case
    decides (insecure). Defaults are those criteria: loading 100%, voltage 0.9
    to 1.1 per unit on every bus, islanded elements skipped."""
    work = copy.deepcopy(net)
    if not solve(work):
        return {"secure": False, "reason": "base_not_converged", "cases": 1}
    ok, why = _within_limits(work, loading_limit, vlim, islanding)
    if not ok:
        return {"secure": False, "reason": f"base_{why}", "cases": 1}
    outages = []
    if "lines" in contingencies:
        outages += [("line", int(i)) for i in work.line.index
                    if str(work.line.at[i, "name"]) != SLACK_LINE_NAME and bool(work.line.at[i, "in_service"])]
    if "gens" in contingencies:
        outages += [("gen", int(i)) for i in work.gen.index if bool(work.gen.at[i, "in_service"])]
    for n, (table, idx) in enumerate(outages, start=2):
        work[table].at[idx, "in_service"] = False
        try:
            converged = solve(work)
            ok, why = _within_limits(work, loading_limit, vlim, islanding) if converged else (False, "not_converged")
        finally:
            work[table].at[idx, "in_service"] = True
        if not ok:
            return {"secure": False, "reason": why, "outage": f"{table} {idx}", "cases": n}
    return {"secure": True, "reason": "", "cases": len(outages) + 1}


# The named rule: the one that labelled the security classifier's training data.
CRITERIA = {"training": {"loading_limit": 100.0, "vlim": (0.9, 1.1), "islanding": "ignore",
                         "contingencies": ("lines", "gens")}}


def screen(net, criteria: str) -> Dict[str, Any]:
    """n1_screen with a named rule (CRITERIA)."""
    return n1_screen(net, **CRITERIA[criteria])

SLACK_BUS_NAME = "Slack"
CATEGORIES = ("fossil_brown_coal_lignite", "fossil_gas", "fossil_oil", "hydro_pumped_storage",
              "hydro_water_reservoir", "solar", "wind_onshore")


# ----------------------------------------------------------------------------
# Inputs
# ----------------------------------------------------------------------------
def network_path(arg: Optional[str]) -> str:
    if arg:
        return arg
    p = os.getenv("NETWORK_MODEL_PATH", "data/digital_twin_ext_grid.json")
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def _django():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
    import django
    django.setup()


def hours_from_db(start: str, end: str, step: int) -> List[Tuple[str, float, Dict[str, Optional[float]]]]:
    """(timestamp, total load, generation totals per category) for every hour of
    [start, end] at the given step that has both measurement rows."""
    _django()
    from data_analytics.hourly import hourly_means
    from scenario_simulation.models import ActualGenerationPerType, TotalLoadActual
    from scenario_simulation.views import generation_totals_from_record
    t0 = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    t1 = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1)
    # Hourly means, as the snapshot simulation reads them (data_analytics/hourly.py).
    load = hourly_means(TotalLoadActual, ["actual_load"], t0, t1)["actual_load"]
    gfields = [f.name for f in ActualGenerationPerType._meta.fields if f.name != "timestamp"]
    gen = hourly_means(ActualGenerationPerType, gfields, t0, t1)
    out = []
    t = t0
    while t < t1:
        ts = pd.Timestamp(t)
        if ts in load.index and load[ts] == load[ts] and ts in gen.index:
            rec = ActualGenerationPerType(timestamp=t, **{f: (None if gen.at[ts, f] != gen.at[ts, f] else float(gen.at[ts, f]))
                                                          for f in gfields})
            out.append((t.isoformat(), float(load[ts]), generation_totals_from_record(rec)))
        t += timedelta(hours=step)
    return out


def hours_from_csv(path: str, step: int) -> List[Tuple[str, float, Dict[str, Optional[float]]]]:
    import pandas as pd
    df = pd.read_csv(path)
    out = []
    for i, r in df.iterrows():
        if i % step:
            continue
        totals = {c: (float(r[c]) if c in df.columns and pd.notna(r[c]) else None) for c in CATEGORIES}
        out.append((str(r["timestamp"]), float(r["total_load"]), totals))
    return out


def load_hours(args) -> List[Tuple[str, float, Dict[str, Optional[float]]]]:
    if args.source == "csv":
        hours = hours_from_csv(args.totals_csv, args.hour_step)
    else:
        hours = hours_from_db(args.start, args.end, args.hour_step)
    if args.max_hours:
        hours = hours[:args.max_hours]
    if not hours:
        raise SystemExit("no hour with both a load and a generation measurement in the requested period")
    return hours


# ----------------------------------------------------------------------------
# Operating points and results
# ----------------------------------------------------------------------------
def reference_point(template, total_load: float, totals: Dict[str, Optional[float]]):
    """The reference adapter of scenario_simulation/utils.py, unchanged."""
    net = copy.deepcopy(template)
    map_loads(net, total_load)
    report = map_generators(net, totals)
    return net, report


def weighted_point(template, total_load: float, totals: Dict[str, Optional[float]], load_w: np.ndarray,
                   cat_w: Dict[str, np.ndarray]):
    """Same totals, allocated with participation factors: load_w over the load
    elements, cat_w[c] over the elements of category c (in the order the
    reference adapter lists them). Missing measurements keep the template, as
    in the reference adapter."""
    net = copy.deepcopy(template)
    classify_generators(net)
    net.load["p_mw"] = float(total_load) * load_w / load_w.sum()
    for c, total in totals.items():
        if total is None:
            continue
        targets = category_targets(net, c)
        if not targets:
            continue
        w = cat_w.get(c)
        if w is None or len(w) != len(targets):
            w = np.ones(len(targets))
        for table in {t for t, _ in targets}:
            net[table]["p_mw"] = net[table]["p_mw"].astype(float)
        for (table, idx), wi in zip(targets, w / w.sum()):
            net[table].at[idx, "p_mw"] = float(total) * float(wi)
    return net


def category_targets(net, category: str) -> List[Tuple[str, int]]:
    out = []
    for table in ("sgen", "gen"):
        if len(net[table]) and ENERGY_CATEGORY_COLUMN in net[table].columns:
            out += [(table, int(i)) for i in net[table][net[table][ENERGY_CATEGORY_COLUMN] == category].index]
    return out


def assessed(net) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Bus voltages and line loadings of the assessed elements (slack bus and
    slack connection excluded, as in extract_results), with the stored limits."""
    buses = net.bus.index[net.bus["name"].astype(str) != SLACK_BUS_NAME]
    lines = net.line.index[net.line["name"].astype(str) != SLACK_LINE_NAME]
    vm = net.res_bus.loc[buses, "vm_pu"].to_numpy(dtype=float)
    ld = net.res_line.loc[lines, "loading_percent"].to_numpy(dtype=float)
    vmin = net.bus.loc[buses, "min_vm_pu"].to_numpy(dtype=float) if "min_vm_pu" in net.bus.columns else np.full(len(buses), 0.9)
    vmax = net.bus.loc[buses, "max_vm_pu"].to_numpy(dtype=float) if "max_vm_pu" in net.bus.columns else np.full(len(buses), 1.1)
    return vm, ld, vmin, vmax


def violations(net, loading_limit: float, vlim: Optional[Tuple[float, float]]) -> Dict[str, int]:
    vm, ld, vmin, vmax = assessed(net)
    lo, hi = (np.full(len(vm), vlim[0]), np.full(len(vm), vlim[1])) if vlim else (vmin, vmax)
    finite_v, finite_l = np.isfinite(vm), np.isfinite(ld)
    return {"voltage": int(np.sum(finite_v & ((vm < lo) | (vm > hi)))),
            "overload": int(np.sum(finite_l & (ld > loading_limit))),
            "nonfinite": int(np.sum(~finite_v) + np.sum(~finite_l))}


def n1_label(net, args, vlim) -> bool:
    """Security label by the named rule (--criteria), or by the explicit options with --criteria custom."""
    if getattr(args, "criteria", "custom") != "custom":
        return screen(net, args.criteria)["secure"]
    return n1_screen(net, args.loading_limit, vlim, args.islanding, contingencies(args))["secure"]


def contingencies(args) -> Tuple[str, ...]:
    return tuple(x.strip() for x in str(getattr(args, "contingencies", "lines,gens")).split(",") if x.strip())


def parse_vlim(text: str) -> Optional[Tuple[float, float]]:
    if text == "stored":
        return None
    a, b = (float(x) for x in text.split(","))
    return (a, b)


# ----------------------------------------------------------------------------
# Subcommands
# ----------------------------------------------------------------------------
def cmd_network_report(args) -> Dict[str, Any]:
    net = pp.from_json(network_path(args.network))
    classify_generators(net)
    by_cat = {}
    for table in ("gen", "sgen"):
        if len(net[table]):
            for c, g in net[table].groupby(ENERGY_CATEGORY_COLUMN):
                d = by_cat.setdefault(str(c), {"gen": 0, "sgen": 0, "template_p_mw": 0.0, "rated_mva_present": 0})
                d[table] += int(len(g))
                d["template_p_mw"] += float(g["p_mw"].fillna(0).sum())
                d["rated_mva_present"] += int(g["sn_mva"].notna().sum()) if "sn_mva" in g.columns else 0
    slack = net.ext_grid.to_dict(orient="records")
    sl = net.line[net.line["name"].astype(str) == SLACK_LINE_NAME]
    lines = net.line[net.line["name"].astype(str) != SLACK_LINE_NAME]
    rep = {
        "file": network_path(args.network),
        "buses": int(len(net.bus)), "bus_voltage_levels_kv": {str(k): int(v) for k, v in net.bus.vn_kv.value_counts().items()},
        "stored_voltage_limits": (net.bus[["min_vm_pu", "max_vm_pu"]].drop_duplicates().values.tolist()
                                  if {"min_vm_pu", "max_vm_pu"} <= set(net.bus.columns) else None),
        "lines": int(len(lines)), "line_types": {str(k): int(v) for k, v in lines["std_type"].value_counts().items()} if "std_type" in lines else None,
        "line_parallel_circuits": {str(k): int(v) for k, v in lines["parallel"].value_counts().items()},
        "line_length_km": {"total": round(float((lines.length_km * lines.parallel).sum()), 1),
                           "min": round(float(lines.length_km.min()), 1), "max": round(float(lines.length_km.max()), 1)},
        "line_rating_ka": {str(k): int(v) for k, v in lines["max_i_ka"].value_counts().items()},
        "line_parameters_per_km": lines[["r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km"]].drop_duplicates().values.tolist(),
        "transformers": int(len(net.trafo)), "loads": int(len(net.load)),
        "load_template_p_mw": float(net.load.p_mw.sum()),
        "generators_by_category": by_cat,
        "slack": slack, "slack_connection": sl[["from_bus", "to_bus", "length_km"]].to_dict(orient="records"),
        "measured_categories_without_elements": [c for c in CATEGORIES if c not in by_cat],
        "element_categories_without_measurement": sorted(c for c in by_cat if c not in CATEGORIES),
    }
    return rep


def cmd_allocation(args) -> Dict[str, Any]:
    template = pp.from_json(network_path(args.network))
    classify_generators(template)
    hours = load_hours(args)
    vlim = parse_vlim(args.voltage_limits)
    rng = np.random.default_rng(args.seed)
    shares = read_shares(args.shares_csv, template) if args.shares_csv else None
    rows, t_start = [], time.time()
    for n_hour, (ts, load, totals) in enumerate(hours, start=1):
        if n_hour % 10 == 0:
            el = time.time() - t_start
            print(f"  hour {n_hour}/{len(hours)}, {el / 60:.0f} min so far, about "
                  f"{el / n_hour * (len(hours) - n_hour) / 60:.0f} min left", flush=True)
        ref, mapping = reference_point(template, load, totals)
        if not solve(ref):
            rows.append({"timestamp": ts, "reference_converged": False})
            continue
        vm0, ld0, _, _ = assessed(ref)
        v0 = violations(ref, args.loading_limit, vlim)
        n1_0 = n1_label(ref, args, vlim) if args.n1 else None
        variants = []
        schemes = [("dirichlet", i) for i in range(args.samples)] + ([("shares", 0)] if shares else [])
        for kind, i in schemes:
            if kind == "dirichlet":
                lw = rng.dirichlet(np.full(len(template.load), args.alpha))
                cw = {c: rng.dirichlet(np.full(max(1, len(category_targets(template, c))), args.alpha)) for c in CATEGORIES}
            else:
                lw, cw = shares
            net = weighted_point(template, load, totals, lw, cw)
            ok = solve(net)
            entry = {"scheme": kind, "sample": i, "converged": ok}
            if ok:
                vm, ld, _, _ = assessed(net)
                v = violations(net, args.loading_limit, vlim)
                entry.update(max_abs_dvm_pu=float(np.nanmax(np.abs(vm - vm0))), max_abs_dloading_pp=float(np.nanmax(np.abs(ld - ld0))),
                             max_loading_percent=float(np.nanmax(ld)), voltage_violations=v["voltage"], overloads=v["overload"],
                             counts_changed=bool(v["voltage"] != v0["voltage"] or v["overload"] != v0["overload"]))
                if args.n1:
                    entry["n1_secure"] = n1_label(net, args, vlim)
                    entry["n1_changed"] = entry["n1_secure"] != n1_0
            variants.append(entry)
        rows.append({"timestamp": ts, "reference_converged": True, "mapping_report": mapping,
                     "reference": {"max_loading_percent": float(np.nanmax(ld0)), "min_vm_pu": float(np.nanmin(vm0)),
                                   "max_vm_pu": float(np.nanmax(vm0)), **v0, "n1_secure": n1_0},
                     "variants": variants})
    return {"criteria": criteria(args), "alpha": args.alpha, "samples_per_hour": args.samples, "seed": args.seed,
            "shares_csv": args.shares_csv, "hours": len(hours), "runtime_s": round(time.time() - t_start, 1),
            "summary": summarize_allocation(rows, args.n1), "rows": rows}


def read_shares(path: str, template) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """Participation factors from a CSV with columns element (load, gen or sgen),
    name and share; shares are normalized within the loads and within each
    generation category. Elements not listed get a zero share."""
    import pandas as pd
    df = pd.read_csv(path)
    key = {(str(r["element"]), str(r["name"])): float(r["share"]) for _, r in df.iterrows()}
    lw = np.array([key.get(("load", str(n)), 0.0) for n in template.load["name"]], dtype=float)
    if lw.sum() <= 0:
        raise SystemExit("the shares file gives no positive load share")
    cw = {}
    for c in CATEGORIES:
        targets = category_targets(template, c)
        w = np.array([key.get((t, str(template[t].at[i, "name"])), 0.0) for t, i in targets], dtype=float)
        if len(w) and w.sum() > 0:
            cw[c] = w
    return lw, cw


def summarize_allocation(rows: List[Dict[str, Any]], with_n1: bool) -> Dict[str, Any]:
    var = [v for r in rows for v in r.get("variants", [])]
    ok = [v for v in var if v.get("converged")]

    def q(vals, p):
        return round(float(np.percentile(vals, p)), 4) if vals else None
    dvm = [v["max_abs_dvm_pu"] for v in ok]
    dld = [v["max_abs_dloading_pp"] for v in ok]
    out = {"hours": len(rows), "hours_reference_converged": sum(1 for r in rows if r.get("reference_converged")),
           "variants": len(var), "variants_converged": len(ok),
           "max_abs_dvm_pu": {"median": q(dvm, 50), "p95": q(dvm, 95), "max": q(dvm, 100)},
           "max_abs_dloading_pp": {"median": q(dld, 50), "p95": q(dld, 95), "max": q(dld, 100)},
           "variants_with_changed_violation_counts": sum(1 for v in ok if v.get("counts_changed")),
           "hours_with_any_changed_violation_count": sum(1 for r in rows if any(v.get("counts_changed") for v in r.get("variants", [])))}
    if with_n1:
        out["variants_with_changed_n1_outcome"] = sum(1 for v in ok if v.get("n1_changed"))
        out["hours_with_any_changed_n1_outcome"] = sum(1 for r in rows if any(v.get("n1_changed") for v in r.get("variants", [])))
    return out


def to_pypower(net) -> Dict[str, Any]:
    from pandapower.converter import to_mpc
    m = to_mpc(net, init="flat")
    m = m.get("mpc", m)
    return {"version": "2", "baseMVA": float(m["baseMVA"]), "bus": np.array(m["bus"], dtype=float),
            "gen": np.array(m["gen"], dtype=float), "branch": np.array(m["branch"], dtype=float)}


def crosscheck_net(net) -> Dict[str, Any]:
    """pandapower Newton-Raphson against PYPOWER on the exported MATPOWER case."""
    from pypower.api import ppoption, runpf
    if not solve(net):
        return {"pandapower_converged": False}
    ppc = to_pypower(net)
    res, ok = runpf(ppc, ppoption(VERBOSE=0, OUT_ALL=0))
    if not ok:
        return {"pandapower_converged": True, "pypower_converged": False}
    lk = net._pd2ppc_lookups["bus"]
    idx = lk[net.bus.index.values]
    dvm = np.abs(net.res_bus.vm_pu.to_numpy() - res["bus"][idx, 7])
    # Angles relative to the slack bus of each solution (reference angles may differ).
    s_pos = list(net.bus.index).index(int(net.ext_grid.bus.iloc[0]))
    va_pp, va_py = net.res_bus.va_degree.to_numpy(), res["bus"][idx, 8]
    dva = np.abs((va_pp - va_pp[s_pos]) - (va_py - va_py[s_pos]))
    f, t = net._pd2ppc_lookups["branch"]["line"]
    dp = np.abs(net.res_line.p_from_mw.to_numpy() - res["branch"][f:t, 13])
    dq = np.abs(net.res_line.q_from_mvar.to_numpy() - res["branch"][f:t, 14])
    return {"pandapower_converged": True, "pypower_converged": True, "max_abs_dvm_pu": float(np.nanmax(dvm)),
            "max_abs_dva_deg": float(np.nanmax(dva)), "max_abs_dp_from_mw": float(np.nanmax(dp)),
            "max_abs_dq_from_mvar": float(np.nanmax(dq))}


def cmd_crosscheck(args) -> Dict[str, Any]:
    template = pp.from_json(network_path(args.network))
    rows = []
    for ts, load, totals in load_hours(args):
        net, _ = reference_point(template, load, totals)
        rows.append({"timestamp": ts, **crosscheck_net(net)})
    both = [r for r in rows if r.get("pypower_converged")]
    worst = {k: max((r[k] for r in both), default=None) for k in ("max_abs_dvm_pu", "max_abs_dva_deg", "max_abs_dp_from_mw", "max_abs_dq_from_mvar")}
    return {"solver_reference": "PYPOWER runpf (Newton-Raphson) on the case exported by pandapower.converter.to_mpc",
            "hours": len(rows), "both_converged": len(both),
            "pandapower_only_converged": sum(1 for r in rows if r.get("pandapower_converged") and not r.get("pypower_converged")),
            "worst_over_hours": worst, "rows": rows}


def cmd_reference(args) -> Dict[str, Any]:
    import pandapower.networks as pn
    out = {}
    for name in args.cases:
        net = getattr(pn, name)()
        out[name] = crosscheck_net(net)
    return {"solver_reference": "PYPOWER runpf on the case exported by pandapower.converter.to_mpc", "cases": out}


def cmd_balance(args) -> Dict[str, Any]:
    """Model slack injection and losses against measured net imports. Net imports
    are the sum over borders of (flow into Greece minus flow out of Greece) from
    the crossborder_flows table (columns <xx>_gr and gr_<xx>)."""
    _django()
    from data_analytics.models import CrossborderFlows
    template = pp.from_json(network_path(args.network))
    flows = {}
    for r in CrossborderFlows.objects.all().filter(
            timestamp__gte=datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc),
            timestamp__lt=datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc) + timedelta(days=1)):
        imp = exp = 0.0
        ok = True
        for f in r._meta.fields:
            if f.name == "timestamp":
                continue
            v = getattr(r, f.name)
            if v is None:
                ok = False
                continue
            if f.name.endswith("_gr"):
                imp += float(v)
            elif f.name.startswith("gr_"):
                exp += float(v)
        ts = r.timestamp if r.timestamp.tzinfo else r.timestamp.replace(tzinfo=timezone.utc)
        flows[ts.astimezone(timezone.utc).isoformat()] = (imp - exp) if ok else None
    rows = []
    for ts, load, totals in load_hours(args):
        net, mapping = reference_point(template, load, totals)
        if not solve(net):
            rows.append({"timestamp": ts, "converged": False})
            continue
        gen_measured = sum(v for v in totals.values() if v is not None)
        rows.append({"timestamp": ts, "converged": True, "load_mw": load, "generation_measured_mw": gen_measured,
                     "unmapped_categories": mapping.get("unmapped_categories"),
                     "slack_p_mw": float(net.res_ext_grid.p_mw.sum()), "losses_mw": float(net.res_line.pl_mw.sum()),
                     "measured_net_imports_mw": flows.get(datetime.fromisoformat(ts).astimezone(timezone.utc).isoformat())})
    paired = [r for r in rows if r.get("converged") and r.get("measured_net_imports_mw") is not None]

    def stats(vals):
        if not vals:
            return None
        a = np.array(vals, dtype=float)
        return {"mean": round(float(a.mean()), 1), "median": round(float(np.median(a)), 1),
                "p5": round(float(np.percentile(a, 5)), 1), "p95": round(float(np.percentile(a, 95)), 1)}
    resid = [r["slack_p_mw"] - r["measured_net_imports_mw"] for r in paired]
    corr = (float(np.corrcoef([r["slack_p_mw"] for r in paired], [r["measured_net_imports_mw"] for r in paired])[0, 1])
            if len(paired) > 2 else None)
    conv = [r for r in rows if r.get("converged")]
    return {"definition": "slack_p_mw = load + losses - mapped generation; residual = slack_p_mw - measured net imports",
            "hours": len(rows), "converged": len(conv), "paired_with_flows": len(paired),
            "losses_percent_of_load": stats([100 * r["losses_mw"] / r["load_mw"] for r in conv if r["load_mw"]]),
            "slack_p_mw": stats([r["slack_p_mw"] for r in conv]),
            "measured_net_imports_mw": stats([r["measured_net_imports_mw"] for r in paired]),
            "residual_mw": stats(resid), "correlation_slack_vs_imports": corr, "rows": rows}


def criteria(args) -> Dict[str, Any]:
    return {"loading_limit_percent": args.loading_limit, "voltage_limits": args.voltage_limits,
            "islanding": args.islanding, "contingencies": getattr(args, "contingencies", "lines,gens")}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["network-report", "allocation", "crosscheck", "reference", "balance"])
    ap.add_argument("--network", default=None, help="pandapower JSON (default: NETWORK_MODEL_PATH or the bundled network)")
    ap.add_argument("--source", choices=["db", "csv"], default="db")
    ap.add_argument("--totals-csv", default=None, help="CSV of hourly measured totals for --source csv")
    ap.add_argument("--start", default=None, help="first day, YYYY-MM-DD (--source db)")
    ap.add_argument("--end", default=None, help="last day, YYYY-MM-DD (--source db)")
    ap.add_argument("--hour-step", type=int, default=1, help="use every n-th hour")
    ap.add_argument("--max-hours", type=int, default=0, help="cap on the number of hours (0: no cap)")
    ap.add_argument("--samples", type=int, default=20, help="random allocations per hour (allocation)")
    ap.add_argument("--alpha", type=float, default=2.0, help="Dirichlet concentration of the random shares; larger is closer to equal")
    ap.add_argument("--shares-csv", default=None, help="participation factors: element,name,share (allocation)")
    ap.add_argument("--n1", action="store_true", help="also compare the N-1 screening outcome (allocation)")
    # Defaults: the criteria that labelled the classifier's training data.
    ap.add_argument("--loading-limit", type=float, default=100.0, help="line loading limit in percent")
    ap.add_argument("--voltage-limits", default="0.9,1.1", help="'min,max' in pu on every bus, or 'stored' for the network's per-bus limits")
    ap.add_argument("--islanding", choices=["insecure", "ignore"], default="ignore")
    ap.add_argument("--criteria", choices=["training", "custom"], default="training",
                    help="named N-1 rule (CRITERIA); custom uses --loading-limit, --voltage-limits, --islanding, --contingencies")
    ap.add_argument("--contingencies", default="lines,gens", help="outages screened: lines, gens, or both")
    ap.add_argument("--cases", nargs="+", default=["case9", "case14", "case30", "case39", "case57", "case118"])
    ap.add_argument("--seed", type=int, default=20260814)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if args.command in ("allocation", "crosscheck", "balance"):
        if args.source == "db" and not (args.start and args.end):
            ap.error("--start and --end are required with --source db")
        if args.source == "csv" and not args.totals_csv:
            ap.error("--totals-csv is required with --source csv")
    if args.command == "balance" and args.source != "db":
        ap.error("balance reads the cross-border flows from the database (--source db)")
    report = {"command": args.command, "network": network_path(args.network), "created_utc": datetime.now(timezone.utc).isoformat()}
    report.update({"network-report": cmd_network_report, "allocation": cmd_allocation, "crosscheck": cmd_crosscheck,
                   "reference": cmd_reference, "balance": cmd_balance}[args.command](args))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(report, f, indent=2, default=lambda x: x if not isinstance(x, float) or math.isfinite(x) else None)
    summary = report.get("summary") or {k: report.get(k) for k in ("hours", "both_converged", "worst_over_hours", "residual_mw",
                                                                     "losses_percent_of_load", "cases", "buses", "lines",
                                                                     "bus_voltage_levels_kv", "line_types",
                                                                     "element_categories_without_measurement") if k in report}
    print(json.dumps(summary, indent=2, default=str)[:3000])
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
