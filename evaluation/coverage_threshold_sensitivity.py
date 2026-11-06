"""Sensitivity of the delivered statistics to time-series coverage.

The governance layer replaces an answer with the incomplete-data diagnostic
when fewer than INCOMPLETE_COVERAGE_THRESHOLD (default 0.5) of the expected
samples of the requested window are present. This script measures what the
deterministic summary would deliver below and above that threshold: complete
days of the benchmark's series are thinned to a given coverage, either by
removing random samples or by one contiguous gap, and the summary of the thinned
day (agent_gateway.analytics, the same code as the runtime) is compared with
the summary of the complete day. Reported per coverage level and removal
pattern: the relative error of the maximum, whether the hour of the maximum is
still found, and the relative error of the mean.

    docker compose exec django_app python evaluation/coverage_threshold_sensitivity.py \\
        --start 2026-01-02 --end 2026-01-31 --out evaluation/results/coverage_sensitivity.json

Series default to the benchmark's targets (benchmark/generate_suite.py,
TIMESERIES_TARGETS); --series table:variable selects others.
"""

import argparse
import json
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from agent_gateway.analytics import summarize_tool_payload  # noqa: E402

UNITS = {"price": "EUR/MWh", "stored_energy": "MWh"}


def _django():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
    import django
    django.setup()


def default_series() -> List[Tuple[str, str]]:
    sys.path.insert(0, os.path.join(ROOT, "benchmark"))
    from generate_suite import TIMESERIES_TARGETS
    return list(TIMESERIES_TARGETS)


def day_step(times: List[str]) -> Optional[int]:
    """The day's own sampling interval in seconds: the most common spacing of its samples."""
    if len(times) < 2:
        return None
    diffs = np.round(np.diff([datetime.fromisoformat(t).timestamp() for t in times])).astype(int)
    vals, counts = np.unique(diffs, return_counts=True)
    return int(vals[np.argmax(counts)])


def complete_days(table: str, variable: str, start: str, end: str, step_s: int) -> Dict[str, List[Tuple[str, float]]]:
    """Days of [start, end] whose series has every sample of its own interval
    (quarter-hourly, half-hourly or hourly, read from the day's data; step_s
    when the day has a single sample), as (ISO time, value) lists."""
    _django()
    from data_analytics.views import model_for_table
    model = model_for_table(table)
    t0 = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    t1 = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1)
    per_day: Dict[str, Dict[str, float]] = {}
    for r in model.objects.filter(timestamp__gte=t0, timestamp__lt=t1).values("timestamp", variable):
        v = r[variable]
        if v is None:
            continue
        ts = r["timestamp"] if r["timestamp"].tzinfo else r["timestamp"].replace(tzinfo=timezone.utc)
        ts = ts.astimezone(timezone.utc)
        per_day.setdefault(ts.date().isoformat(), {})[ts.isoformat()] = float(v)
    out = {}
    for d, vals in per_day.items():
        items = sorted(vals.items())
        step = day_step([t for t, _ in items]) or step_s
        if step in (900, 1800, 3600) and len(items) == int(round(86400 / step)) \
                and all(np.isfinite(x) for _, x in items):
            out[d] = items
    return out


def summary(table: str, variable: str, day: str, rows: List[Tuple[str, float]]) -> Optional[Dict[str, Any]]:
    unit = UNITS.get(variable, "MW")
    payload = {"figure_label": table, "x_axis_label": "timestamp", "y_axis_label": f"{variable} ({unit})", "unit": unit,
               "variable": variable, "data": [{"timestamp": t, variable: v} for t, v in rows]}
    return summarize_tool_payload("data_retrieval", payload, {"table": table, "variable": variable, "start_date": day})


def thin(rows: List[Tuple[str, float]], keep: int, pattern: str, rng: random.Random) -> List[Tuple[str, float]]:
    n = len(rows)
    if keep >= n:
        return list(rows)
    if pattern == "random":
        idx = sorted(rng.sample(range(n), keep))
    else:
        gap = n - keep
        s = rng.randrange(0, n - gap + 1)
        idx = [i for i in range(n) if not (s <= i < s + gap)]
    return [rows[i] for i in idx]


def rel(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None:
        return None
    return abs(a - b) / abs(b) if b else (0.0 if a == b else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--series", nargs="*", default=None, help="table:variable pairs (default: the benchmark targets)")
    ap.add_argument("--coverage", nargs="+", type=float, default=[0.9, 0.75, 0.6, 0.5, 0.4, 0.25, 0.1])
    ap.add_argument("--patterns", nargs="+", choices=["random", "gap"], default=["random", "gap"])
    ap.add_argument("--samples", type=int, default=50, help="thinned copies per day, coverage and pattern")
    ap.add_argument("--step-seconds", type=int, default=int(os.getenv("EXPECTED_STEP_SECONDS", "3600") or 3600))
    ap.add_argument("--threshold", type=float, default=float(os.getenv("INCOMPLETE_COVERAGE_THRESHOLD", "0.5") or 0.5))
    ap.add_argument("--seed", type=int, default=20260814)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from agent_gateway.analytics import parse_cadences
    by_table = parse_cadences(os.getenv("EXPECTED_STEP_SECONDS_BY_TABLE", ""))
    series = [tuple(s.split(":", 1)) for s in args.series] if args.series else default_series()
    rng = random.Random(args.seed)
    cells: Dict[Tuple[float, str], Dict[str, List[float]]] = {}
    days_used: Dict[str, int] = {}
    for table, variable in series:
        days = complete_days(table, variable, args.start, args.end, by_table.get(table, args.step_seconds))
        days_used[f"{table}.{variable}"] = len(days)
        steps = sorted({day_step([t for t, _ in rows]) for rows in days.values()} - {None})
        days_used[f"{table}.{variable}.interval_seconds"] = steps
        for day, rows in days.items():
            full = summary(table, variable, day, rows)
            if not full or "max" not in full:
                continue
            fmax, ftime, fmean = full["max"]["value"], full["max"]["time"], full.get("mean")
            for c in args.coverage:
                keep = max(1, int(round(c * len(rows))))
                for pattern in args.patterns:
                    cell = cells.setdefault((c, pattern), {"max_rel": [], "peak_found": [], "mean_rel": []})
                    for _ in range(args.samples):
                        sm = summary(table, variable, day, thin(rows, keep, pattern, rng))
                        if not sm or "max" not in sm:
                            continue
                        cell["max_rel"].append(rel(sm["max"]["value"], fmax))
                        cell["peak_found"].append(1.0 if sm["max"]["time"] == ftime else 0.0)
                        r = rel(sm.get("mean"), fmean)
                        if r is not None:
                            cell["mean_rel"].append(r)

    def q(v, p):
        v = [x for x in v if x is not None]
        return round(100 * float(np.percentile(v, p)), 2) if v else None
    table_rows = []
    for (c, pattern), cell in sorted(cells.items(), key=lambda x: (-x[0][0], x[0][1])):
        table_rows.append({"coverage": c, "pattern": pattern, "n": len(cell["max_rel"]),
                           "withheld_by_layer": c < args.threshold,
                           "max_rel_error_percent": {"median": q(cell["max_rel"], 50), "p95": q(cell["max_rel"], 95)},
                           "peak_hour_found_percent": round(100 * float(np.mean(cell["peak_found"])), 1) if cell["peak_found"] else None,
                           "mean_rel_error_percent": {"median": q(cell["mean_rel"], 50), "p95": q(cell["mean_rel"], 95)}})
    report = {"created_utc": datetime.now(timezone.utc).isoformat(), "period": [args.start, args.end],
              "threshold": args.threshold, "step_seconds": args.step_seconds, "samples": args.samples, "seed": args.seed,
              "complete_days_per_series": days_used, "results": table_rows}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(report, f, indent=2)
    for r in table_rows:
        print(f"coverage {r['coverage']:.2f} {r['pattern']:6s} n={r['n']:5d} max err median/p95 "
              f"{r['max_rel_error_percent']['median']}/{r['max_rel_error_percent']['p95']}%  peak found {r['peak_hour_found_percent']}%"
              f"{'  (withheld by the layer)' if r['withheld_by_layer'] else ''}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
