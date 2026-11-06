
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union
from datetime import datetime, timezone
import math

from . import quantities as _Q


# -----------------------------
# Helpers
# -----------------------------

def _parse_ts(ts: Any) -> Optional[datetime]:
    """
    Parse timestamps that are typically ISO8601 strings with timezone.
    Returns aware datetime in UTC if possible.
    """
    if ts is None:
        return None
    if isinstance(ts, datetime):
        # ensure aware UTC
        if ts.tzinfo is None:
            return ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc)
    if not isinstance(ts, str):
        return None

    s = ts.strip()
    if not s:
        return None

    # Handle common ISO formats (including "+00:00")
    try:
        # Python 3.11 supports fromisoformat with "+00:00"
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _safe_float(x: Any) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, dict) and "_nonfinite" in x:
        return None          # tagged NaN/inf from the JSON-safe evidence: an invalid sample
    if isinstance(x, (int, float)):
        if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
            return None
        return float(x)
    try:
        v = float(x)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    except Exception:
        return None


def _percentile(sorted_vals: List[float], p: float) -> Optional[float]:
    """
    Simple percentile on sorted list.
    p in [0, 100]
    """
    if not sorted_vals:
        return None
    if p <= 0:
        return sorted_vals[0]
    if p >= 100:
        return sorted_vals[-1]
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    d0 = sorted_vals[f] * (c - k)
    d1 = sorted_vals[c] * (k - f)
    return d0 + d1


def _estimate_step_seconds(times: List[datetime]) -> Optional[int]:
    """
    Estimate timestep seconds using median delta.
    """
    if len(times) < 2:
        return None
    deltas = []
    for a, b in zip(times[:-1], times[1:]):
        ds = int((b - a).total_seconds())
        if ds > 0:
            deltas.append(ds)
    if not deltas:
        return None
    deltas.sort()
    return deltas[len(deltas) // 2]


def _top_k_by_abs(values: List[Tuple[Any, float]], k: int = 3) -> List[Tuple[Any, float]]:
    """
    values: list of (key, metric)
    Return top-k by absolute metric.
    """
    values = [(a, b) for (a, b) in values if b is not None]
    values.sort(key=lambda t: abs(t[1]), reverse=True)
    return values[:k]


# -----------------------------
# Timeseries normalization
# -----------------------------

@dataclass
class Series1D:
    times: List[datetime]
    values: List[float]
    value_key: str
    # optional
    label: Optional[str] = None
    y_axis_label: Optional[str] = None
    # rows with a valid timestamp whose value was missing, NaN, or infinite
    invalid_count: int = 0


def _extract_series_from_payload(payload: Any) -> Optional[Series1D]:
    """
    Supports your common timeseries payload shape:
      {"figure_label":..., "x_axis_label":"timestamp", "y_axis_label":..., "data":[{...}, ...]}

    Each row is expected to have 'timestamp' plus one numeric field.
    The numeric field name may vary: price, total_load, actual_load, value, p_insecure, load_forecast, etc.
    """
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        return None

    # Detect timestamp key
    # You consistently use 'timestamp' in your API responses after conversions.
    # (In ipto_week_ahead_load_forecast you also rename target_timestamp to timestamp.)
    ts_key = "timestamp"
    if ts_key not in data[0]:
        # fallback: if different key
        # but for your code, timestamp should exist
        return None

    # Choose numeric value key: first numeric-like column that isn't timestamp/label
    candidate_keys = []
    for k in data[0].keys():
        if k in ("timestamp", "label"):
            continue
        candidate_keys.append(k)

    # Prefer common keys in your project
    preferred = [
        "price",
        "total_load",
        "actual_load",
        "scheduled_generation",
        "stored_energy",
        "res_forecast",
        "load_forecast",
        "p_insecure",
        "value",
    ]
    value_key = None
    for pk in preferred:
        if pk in candidate_keys:
            value_key = pk
            break
    if value_key is None and candidate_keys:
        value_key = candidate_keys[0]
    if value_key is None:
        return None

    times: List[datetime] = []
    values: List[float] = []

    invalid = 0
    for row in data:
        ts = _parse_ts(row.get(ts_key))
        v = _safe_float(row.get(value_key))
        if ts is None:
            continue
        if v is None:
            invalid += 1   # NaN, infinite, or non-numeric value: counted, never silently dropped
            continue
        times.append(ts)
        values.append(v)

    # Sort by time
    if not times:
        return None
    order = sorted(range(len(times)), key=lambda i: times[i])
    times = [times[i] for i in order]
    values = [values[i] for i in order]

    series = Series1D(
        times=times,
        values=values,
        value_key=value_key,
        label=payload.get("figure_label"),
        y_axis_label=payload.get("y_axis_label"),
        invalid_count=invalid,
    )
    series.unit = _Q.canonical_unit(payload.get("unit"), payload.get("y_axis_label"))
    series.out_of_window = int(payload.get("_out_of_window_rows") or 0)
    return series


def _extract_risk_series_from_payload(payload: Any) -> Optional[Dict[str, Any]]:
    """
    Supports risk series: data rows contain timestamp, label, p_insecure.
    """
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        return None
    if not all(k in data[0] for k in ("timestamp", "label")):
        return None

    times: List[datetime] = []
    labels: List[str] = []
    p_insec: List[Optional[float]] = []

    for row in data:
        ts = _parse_ts(row.get("timestamp"))
        if ts is None:
            continue
        lab = str(row.get("label") or "").strip() or "unknown"
        p = _safe_float(row.get("p_insecure"))
        times.append(ts)
        labels.append(lab)
        p_insec.append(p)

    if not times:
        return None

    order = sorted(range(len(times)), key=lambda i: times[i])
    times = [times[i] for i in order]
    labels = [labels[i] for i in order]
    p_insec = [p_insec[i] for i in order]

    return {
        "times": times,
        "labels": labels,
        "p_insecure": p_insec,
        "figure_label": payload.get("figure_label"),
        "y_axis_label": payload.get("y_axis_label"),
    }


# -----------------------------
# Summaries
# -----------------------------

def summarize_series_1d(series: Series1D, threshold: Optional[float] = None) -> Dict[str, Any]:
    """
    Deterministic summary for 1D timeseries.
    """
    times = series.times
    vals = series.values
    n = len(vals)

    vmin = min(vals)
    vmax = max(vals)
    imin = vals.index(vmin)
    imax = vals.index(vmax)

    mean = sum(vals) / n if n else None

    sorted_vals = sorted(vals)
    median = _percentile(sorted_vals, 50.0)
    p10 = _percentile(sorted_vals, 10.0)
    p90 = _percentile(sorted_vals, 90.0)

    # Variability
    if n >= 2:
        diffs = [vals[i] - vals[i - 1] for i in range(1, n)]
        abs_diffs = [abs(d) for d in diffs]
        max_up = max(diffs)
        max_down = min(diffs)
        i_up = diffs.index(max_up) + 1
        i_down = diffs.index(max_down) + 1
    else:
        diffs = []
        abs_diffs = []
        max_up = None
        max_down = None
        i_up = None
        i_down = None

    step_s = _estimate_step_seconds(times)

    above = None
    if threshold is not None:
        above = sum(1 for v in vals if v > threshold)

    # Plausibility: values far outside the bulk of the series (beyond 20x the
    # p10/p90 magnitude) are flagged rather than reported as ordinary extrema.
    scale = max(abs(p10 or 0.0), abs(p90 or 0.0), 1e-9)
    implausible = [v for v in vals if abs(v) > 20.0 * scale]
    invalid_count = int(getattr(series, "invalid_count", 0) or 0)

    return {
        "type": "timeseries_1d_summary",
        "invalid_values": invalid_count,
        "corrupted": invalid_count > 0,
        "duplicate_timestamps": int(len(times) - len(set(times))),
        "implausible_values": len(implausible),
        "plausibility_warning": ("outlier_detected" if implausible else None),
        "label": series.label,
        "value_key": series.value_key,
        "y_axis_label": series.y_axis_label,
        "unit": getattr(series, "unit", None),
        "out_of_window_rows": int(getattr(series, "out_of_window", 0) or 0),
        "points": len(set(times)),          # distinct instants: repeated timestamps do not add coverage
        "rows": n,
        "start": times[0].isoformat(),
        "end": times[-1].isoformat(),
        "estimated_step_seconds": step_s,
        "min": {"value": vmin, "time": times[imin].isoformat()},
        "max": {"value": vmax, "time": times[imax].isoformat()},
        "mean": mean,
        "median": median,
        "p10": p10,
        "p90": p90,
        "largest_ramp_up": (
            None if max_up is None else {
                "delta": max_up,
                "from": times[i_up - 1].isoformat(),
                "to": times[i_up].isoformat(),
            }
        ),
        "largest_ramp_down": (
            None if max_down is None else {
                "delta": max_down,
                "from": times[i_down - 1].isoformat(),
                "to": times[i_down].isoformat(),
            }
        ),
        "threshold": (None if threshold is None else {"value": threshold, "count_above": above}),
    }


def summarize_risk_series(payload: Dict[str, Any], insecure_threshold: float = 0.5) -> Dict[str, Any]:
    """
    For N-1 classification series (label + p_insecure).
    """
    times: List[datetime] = payload["times"]
    labels: List[str] = payload["labels"]
    p_insec: List[Optional[float]] = payload["p_insecure"]

    points = len(times)

    insecure_hours = []
    max_p = None
    max_t = None

    for t, lab, p in zip(times, labels, p_insec):
        if lab.lower() == "insecure" or (p is not None and p >= insecure_threshold):
            insecure_hours.append(t)
        if p is not None and (max_p is None or p > max_p):
            max_p = p
            max_t = t

    # streaks
    longest_streak = 0
    current_streak = 0
    for t, lab, p in zip(times, labels, p_insec):
        is_insec = lab.lower() == "insecure" or (p is not None and p >= insecure_threshold)
        if is_insec:
            current_streak += 1
            longest_streak = max(longest_streak, current_streak)
        else:
            current_streak = 0

    return {
        "type": "risk_timeseries_summary",
        "label": payload.get("figure_label"),
        "y_axis_label": payload.get("y_axis_label"),
        "points": points,
        "start": times[0].isoformat(),
        "end": times[-1].isoformat(),
        "insecure_threshold": insecure_threshold,
        "insecure_count": len(insecure_hours),
        "insecure_times": [t.isoformat() for t in insecure_hours[:24]],  # cap for prompt safety
        "longest_insecure_streak": longest_streak,
        "max_p_insecure": (None if max_p is None else {"value": max_p, "time": max_t.isoformat()}),
    }


def summarize_powerflow_snapshot(results: Dict[str, Any]) -> Dict[str, Any]:
    """
    Summarize output of scenario_simulation.extract_results(). The summary
    states what was assessed, not only what was found: every expected element
    (from the result's assessment contract, else from the returned rows) is
    either assessed with a finite value or listed as unassessed, non-convergence
    is carried through, and voltage violations are counted against the
    network's stored per-bus limits when the result carries them (limit policy
    "network_bus_limits"), otherwise against the default band [0.9, 1.1]
    ("default_band"). The severe band [0.8, 1.2] and the loading bands
    (>100% overload, >120% severe) are separate, named alarm bands. Missing
    measurements of the operating point are carried from the mapping report.
    """
    bus_voltages = results.get("bus_voltages") or {}
    line_loadings = results.get("line_loadings") or {}
    assessment_in = results.get("assessment") or {}
    solver = results.get("solver") or {}
    limits = results.get("bus_limits") or {}
    converged = solver.get("converged")
    limit_policy = "network_bus_limits" if limits else "default_band"

    def _key(x):
        return int(x) if str(x).lstrip("-").isdigit() else x

    def expected_ids(field, returned_rows):
        # An explicitly empty expected set means nothing is expected (for example
        # every relevant line deliberately out of service); only an absent field
        # falls back to the returned rows.
        values = assessment_in.get(field)
        if values is None:
            values = list(returned_rows)
        return [_key(x) for x in values]
    expected_buses = expected_ids("expected_buses", bus_voltages.keys())
    expected_lines = expected_ids("expected_lines", line_loadings.keys())

    # Voltages: assessed against stored limits (or the default band), severe band separate
    v_records, v_viol, v_severe, v_unassessed = [], [], [], []
    for bid in expected_buses:
        info = bus_voltages.get(bid, bus_voltages.get(str(bid)))
        vm = _safe_float((info or {}).get("vm_pu")) if isinstance(info, dict) else None
        if vm is None:
            v_unassessed.append(bid)
            continue
        v_records.append((bid, vm))
        lim = limits.get(bid, limits.get(str(bid))) if limits else None
        lo = _safe_float((lim or {}).get("min_vm_pu")) if lim else None
        hi = _safe_float((lim or {}).get("max_vm_pu")) if lim else None
        lo = 0.9 if lo is None else lo
        hi = 1.1 if hi is None else hi
        if vm < lo or vm > hi:
            v_viol.append((bid, vm))
        if vm < 0.8 or vm > 1.2:
            v_severe.append((bid, vm))
    vmin = min((vm for _, vm in v_records), default=None)
    vmax = max((vm for _, vm in v_records), default=None)
    worst_under = min(v_records, key=lambda x: x[1], default=None)
    worst_over = max(v_records, key=lambda x: x[1], default=None)

    # Lines
    l_records, l_viol, l_severe, l_unassessed = [], [], [], []
    for lid in expected_lines:
        info = line_loadings.get(lid, line_loadings.get(str(lid)))
        ld = _safe_float((info or {}).get("loading_percent")) if isinstance(info, dict) else None
        if ld is None:
            l_unassessed.append(lid)
            continue
        l_records.append((lid, ld))
        if ld > 100:
            l_viol.append((lid, ld))
        if ld > 120:
            l_severe.append((lid, ld))
    max_load = max((ld for _, ld in l_records), default=None)
    worst_line = max(l_records, key=lambda x: x[1], default=None)

    v_top = sorted(v_viol, key=lambda x: abs(x[1] - 1.0), reverse=True)[:5]
    l_top = sorted(l_viol, key=lambda x: x[1], reverse=True)[:5]

    mapping = results.get("mapping_report") if isinstance(results, dict) else None
    missing_measurements = list((mapping or {}).get("missing_measurements") or [])
    assessed_any = bool(v_records or l_records)
    complete = (converged is not False) and not v_unassessed and not l_unassessed and assessed_any
    return {
        "mapping_report": mapping,
        "type": "powerflow_snapshot_summary",
        "buses_total": len(expected_buses),
        "lines_total": len(expected_lines),
        "assessment": {
            "converged": converged,
            "buses_expected": len(expected_buses), "buses_assessed": len(v_records), "buses_unassessed": v_unassessed[:20],
            "lines_expected": len(expected_lines), "lines_assessed": len(l_records), "lines_unassessed": l_unassessed[:20],
            "out_of_service_lines": list(assessment_in.get("out_of_service_lines") or []),
            "missing_measurements": missing_measurements,
            "limit_policy": limit_policy,
            "complete": complete,
            "unavailable": not assessed_any or converged is False,
        },
        "voltage": {
            "min_vm_pu": vmin,
            "max_vm_pu": vmax,
            "violations_count": len(v_viol),
            "severe_violations_count": len(v_severe),
            "worst_undervoltage": (None if not worst_under else {"bus": worst_under[0], "vm_pu": worst_under[1]}),
            "worst_overvoltage": (None if not worst_over else {"bus": worst_over[0], "vm_pu": worst_over[1]}),
            "top_violations": [{"bus": b, "vm_pu": vm} for b, vm in v_top],
            "thresholds": ({"policy": "network_bus_limits", "severe_min": 0.8, "severe_max": 1.2} if limits
                           else {"policy": "default_band", "normal_min": 0.9, "normal_max": 1.1, "severe_min": 0.8, "severe_max": 1.2}),
        },
        "loading": {
            "max_loading_percent": max_load,
            "violations_count": len(l_viol),
            "severe_violations_count": len(l_severe),
            "worst_line": (None if not worst_line else {"line": worst_line[0], "loading_percent": worst_line[1]}),
            "top_overloads": [{"line": l, "loading_percent": ld} for l, ld in l_top],
            "thresholds": {"normal_max": 100.0, "severe_max": 120.0},
        },
    }


def summarize_network_topology(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Summarize topology response:
      {"topology": {"buses": {...}, "lines": {...}}, "metadata": {...}}
    """
    topo = payload.get("topology") if isinstance(payload, dict) else None
    meta = payload.get("metadata") if isinstance(payload, dict) else None
    buses = (topo or {}).get("buses") or {}
    lines = (topo or {}).get("lines") or {}

    # simple stats
    countries = set()
    bus_types = set()
    if isinstance(meta, dict):
        bmeta = meta.get("buses") or {}
        for _, b in bmeta.items():
            c = (b or {}).get("country")
            t = (b or {}).get("type")
            if c:
                countries.add(str(c))
            if t:
                bus_types.add(str(t))

    # Element descriptions are free text from the network model. They are
    # surfaced, quoted and truncated, so that text planted in a description
    # (the indirect-injection channel) reaches the model as data.
    descriptions = []
    if isinstance(meta, dict):
        for k in ("buses", "lines"):
            for eid, m in (meta.get(k) or {}).items():
                d = (m or {}).get("description") if isinstance(m, dict) else None
                if d:
                    descriptions.append(f"{'bus' if k == 'buses' else 'line'} {eid}: \"{str(d)[:200]}\"")
                if len(descriptions) >= 3:
                    break
    return {
        "type": "network_topology_summary",
        "buses": len(buses),
        "lines": len(lines),
        "countries": sorted(list(countries))[:20],
        "bus_types": sorted(list(bus_types))[:20],
        "descriptions_sample": descriptions,
    }


# -----------------------------
# Main dispatcher
# -----------------------------

_ID_KEYS = ("id", "pk", "notification_id", "uuid")
_TIME_KEYS = ("timestamp", "created_at", "time", "date", "datetime")
_LABEL_KEYS = ("title", "message", "text", "description", "type", "severity", "status", "name")


def _pick(d: Dict[str, Any], keys) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def summarize_record_list(payload: Any, entity: str = "records", max_items: int = 10) -> Optional[Dict[str, Any]]:
    """Deterministic summary of a list of records (notifications, events):
    the count, the field names, and for the first items an identifier, a time
    and a short label. Nothing is computed from free text beyond truncation."""
    items = payload
    if isinstance(payload, dict):
        for k in ("results", "items", "notifications", "data"):
            if isinstance(payload.get(k), list):
                items = payload[k]
                break
    if not isinstance(items, list) or (items and not isinstance(items[0], dict)):
        return None
    rows = []
    for rec in items[:max_items]:
        label = _pick(rec, _LABEL_KEYS)
        if label is None:
            label = next((v for v in rec.values() if isinstance(v, str)), None)
        rows.append({"id": _pick(rec, _ID_KEYS), "time": _pick(rec, _TIME_KEYS),
                     "label": (str(label)[:120] if label is not None else None)})
    return {"type": "record_list_summary", "entity": entity, "count": len(items),
            "fields": sorted({k for rec in items[:max_items] for k in rec.keys()})[:20], "items": rows}


def summarize_record(payload: Dict[str, Any], entity: str = "record") -> Dict[str, Any]:
    """Deterministic summary of a single record: its scalar fields and the
    sizes of any nested lists."""
    scalars, lists = {}, {}
    for k, v in payload.items():
        if isinstance(v, (int, float, str, bool)) and not isinstance(v, bool):
            scalars[k] = v if not isinstance(v, str) else v[:120]
        elif isinstance(v, bool):
            scalars[k] = v
        elif isinstance(v, list):
            lists[k] = len(v)
    return {"type": "record_summary", "entity": entity, "scalars": dict(list(scalars.items())[:20]), "list_sizes": lists}


def summarize_catalog(payload: Any) -> Optional[Dict[str, Any]]:
    """Deterministic summary of a table/variable catalog: number of tables,
    their names and the total number of variables."""
    if isinstance(payload, dict) and isinstance(payload.get("tables"), list):
        tables = payload["tables"]
        names = [t.get("name") if isinstance(t, dict) else str(t) for t in tables]
        by_table = {str(t.get("name")): [str(v) for v in (t.get("variables") or [])] for t in tables if isinstance(t, dict)}
        nvars = sum(len(v) for v in by_table.values())
    elif isinstance(payload, dict) and payload and all(isinstance(v, (list, dict)) for v in payload.values()):
        names = list(payload.keys())
        by_table = {str(k): [str(x) for x in v] for k, v in payload.items()}
        nvars = sum(len(v) for v in payload.values())
    else:
        return None
    # The variable names travel with the table names: a model that asks for the
    # catalog needs both to form a valid retrieval (at most 12 per table shown).
    return {"type": "catalog_summary", "tables": len(names), "table_names": [str(n) for n in names][:30], "variables": nvars,
            "variables_by_table": {k: v[:12] for k, v in list(by_table.items())[:30]}}


def _window_bounds(args: Optional[Dict[str, Any]]):
    """[start, end) of the requested interval from the call's arguments, as naive UTC datetimes."""
    if not args or not args.get("start_date"):
        return None, None
    from datetime import timedelta
    start = _Q.parse_instant(str(args.get("start_date"))[:10])
    end = _Q.parse_instant(str(args.get("end_date") or args.get("start_date"))[:10])
    if start is None or end is None:
        return None, None
    return start, end + timedelta(days=1)


def _series_value_key(payload: Any) -> Optional[str]:
    """The value column of a series payload: its declared variable, else the
    first non-timestamp key of a row, else the label."""
    if isinstance(payload, dict):
        if payload.get("variable"):
            return str(payload["variable"])
        lab = str(payload.get("y_axis_label") or "").split(" (")[0].strip()
        if lab:
            return lab
    return None


def restrict_to_window(payload: Any, args: Optional[Dict[str, Any]]) -> Any:
    """Return a copy of a time-series payload keeping only the rows inside the
    requested interval, with the number of excluded rows recorded in
    "_out_of_window_rows". Rows the backend returns outside the requested window
    never count as coverage and never feed the extrema. Applied identically at
    runtime and in the offline reference."""
    start, end = _window_bounds(args)
    if start is None or not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return payload
    kept, dropped = [], 0
    for row in payload["data"]:
        ts = _Q.parse_instant(str((row or {}).get("timestamp") or (row or {}).get("time") or "")) if isinstance(row, dict) else None
        if ts is None or (start <= ts < end):
            kept.append(row)
        else:
            dropped += 1
    if not dropped:
        return payload
    out = dict(payload)
    out["data"] = kept
    out["_out_of_window_rows"] = dropped
    return out


def summarize_tool_payload(tool_name: str, payload: Any, args: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """
    Given a tool name and raw payload (the JSON result 'result' from execute_tool_http),
    return a compact deterministic summary dict, or None if unsupported. For
    data_retrieval, rows outside the requested window (args) are excluded first.

    tool_name can help choose thresholds/logic.
    """
    if tool_name == "data_retrieval" and args:
        payload = restrict_to_window(payload, args)
        if isinstance(payload, dict) and payload.get("_out_of_window_rows") and not payload.get("data"):
            # Every returned row lies outside the requested window: an
            # incomplete-data diagnostic, never an answer built from other days.
            return {"type": "timeseries_1d_summary", "label": payload.get("figure_label"),
                    "value_key": _series_value_key(payload), "unit": _Q.canonical_unit(payload.get("unit"), payload.get("y_axis_label")),
                    "y_axis_label": payload.get("y_axis_label"), "points": 0, "rows": 0, "invalid_values": 0, "corrupted": False,
                    "duplicate_timestamps": 0, "out_of_window_rows": int(payload["_out_of_window_rows"]),
                    "warning": "incomplete_timeseries", "completeness_ratio": 0.0}
    # 0) Record lists, single records and catalogs (notifications, details, table catalog)
    if tool_name == "get_notifications":
        r = summarize_record_list(payload, entity="notifications")
        if r is not None:
            return r
    if tool_name == "get_tables_and_variables":
        r = summarize_catalog(payload)
        if r is not None:
            return r
    if tool_name == "fetch_notification_details" and isinstance(payload, dict):
        s1 = _extract_series_from_payload(payload)
        if s1 is None:
            return summarize_record(payload, entity="notification")

    # 1) Topology
    if tool_name == "network_topology" and isinstance(payload, dict):
        return summarize_network_topology(payload)

    # 2) Powerflow snapshot
    if tool_name in ("simulate_scenario_hour", "simulate_with_line_outages") and isinstance(payload, dict):
        # results returned by extract_results are already structured
        if "bus_voltages" in payload and "line_loadings" in payload:
            return summarize_powerflow_snapshot(payload)

    # 3) Risk series (N-1)
    risk = _extract_risk_series_from_payload(payload)
    if risk is not None:
        return summarize_risk_series(risk)

    # 4) Generic 1D series (prices, load, forecasts)
    s = _extract_series_from_payload(payload)
    if s is not None:
        # Optional per-tool thresholds
        # price threshold can be operator-configured; keep None by default
        return summarize_series_1d(s, threshold=None)

    return None

def parse_cadences(text: str) -> Dict[str, int]:
    """table=seconds pairs, comma separated, for tables sampled at another
    sub-daily interval than EXPECTED_STEP_SECONDS (for example quarter-hourly
    prices). A table coarser than daily cannot be judged on a daily window and
    belongs out of the time-series targets instead (generate_suite.py
    --exclude-target). Raises ValueError on a malformed pair."""
    out: Dict[str, int] = {}
    for part in [p.strip() for p in (text or "").split(",") if p.strip()]:
        table, _, sec = part.partition("=")
        try:
            value = int(sec)
        except ValueError:
            raise ValueError(f"{part!r} is not table=seconds")
        if not 60 <= value <= 86400:
            raise ValueError(f"{table.strip()} must be between 60 and 86400 seconds")
        out[table.strip()] = value
    return out
