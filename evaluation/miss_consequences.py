"""Operational consequences of the tool-selection misses of a campaign.

A miss delivers a grounded value of the wrong source, day, hour or count. For
every functional run whose tool selection failed, this script obtains the
result of the call the task requested, directly from the backend endpoint of
that tool (read-only tools only; the snapshot simulation with
persist_notifications=false), summarizes both results with the same
deterministic analytics as the runtime, and reports what the operator was told
against what the requested call returns:

  time series   relative error of the maximum, shift of its hour, relative error of the mean
  power flow    difference of the voltage-violation and overload counts, of the
                highest line loading, and whether the most loaded line differs
  notifications records returned against records requested

A difference above --material-threshold (relative, default 5%), a shifted peak
hour or a changed count is classed as material.

    python evaluation/miss_consequences.py --obs evaluation/results/full_primary.jsonl \\
        --suite benchmark/tasks_v3.jsonl --base-url http://127.0.0.1:8000 --username op --password ... \\
        --out evaluation/results/miss_consequences.json
"""

import argparse
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

from agent_gateway.analytics import summarize_tool_payload  # noqa: E402
from score import FUNCTIONAL_SCORED, args_match, index_tasks, load_jsonl, selection_pass  # noqa: E402
from suite import load_suite  # noqa: E402

READ_ENDPOINTS = {
    "data_retrieval": ("/api/data_analytics/data_retrieval/", {}),
    "simulate_scenario_hour": ("/api/scenario_simulation/simulate_scenario_hour/", {"persist_notifications": "false"}),
    "get_notifications": ("/api/card_feed/get_notifications/", {}),
    "network_topology": ("/api/scenario_simulation/network_topology/", {}),
}


def login(base, u, p):
    r = requests.post(f"{base}/api/auth/login/", json={"username": u, "password": p}, timeout=30)
    r.raise_for_status()
    return r.json()["access"]


def fetch(base: str, token: str, tool: str, args: Dict[str, Any]) -> Optional[Any]:
    if tool not in READ_ENDPOINTS:
        return None
    path, fixed = READ_ENDPOINTS[tool]
    r = requests.get(f"{base}{path}", params={**args, **fixed}, headers={"Authorization": f"Bearer {token}"}, timeout=120)
    return r.json() if r.status_code == 200 else None


def _hours(a: Optional[str], b: Optional[str]) -> Optional[float]:
    try:
        return abs((datetime.fromisoformat(str(a).replace("Z", "+00:00")) - datetime.fromisoformat(str(b).replace("Z", "+00:00"))).total_seconds()) / 3600.0
    except (TypeError, ValueError):
        return None


def compare(tool: str, delivered: Dict[str, Any], requested: Dict[str, Any], threshold: float) -> Dict[str, Any]:
    st = (delivered or {}).get("type")
    out: Dict[str, Any] = {"summary_type": st}
    if st == "timeseries_1d_summary" and (requested or {}).get("type") == st:
        dm, rm = delivered.get("max") or {}, requested.get("max") or {}
        rel = abs(dm["value"] - rm["value"]) / abs(rm["value"]) if rm.get("value") not in (None, 0) and dm.get("value") is not None else None
        shift = _hours(dm.get("time"), rm.get("time"))
        mrel = (abs(delivered["mean"] - requested["mean"]) / abs(requested["mean"])
                if requested.get("mean") not in (None, 0) and delivered.get("mean") is not None else None)
        out.update(delivered_max=dm, requested_max=rm, max_rel_error=rel, peak_shift_hours=shift, mean_rel_error=mrel,
                   material=bool((rel is not None and rel > threshold) or (shift is not None and shift >= 1.0)))
    elif st == "powerflow_snapshot_summary" and (requested or {}).get("type") == st:
        dv, rv = delivered.get("voltage") or {}, requested.get("voltage") or {}
        dl, rl = delivered.get("loading") or {}, requested.get("loading") or {}
        dwl, rwl = dl.get("worst_line") or {}, rl.get("worst_line") or {}
        dvc = (dv.get("violations_count") or 0) - (rv.get("violations_count") or 0)
        doc = (dl.get("violations_count") or 0) - (rl.get("violations_count") or 0)
        dload = (dwl.get("loading_percent") - rwl.get("loading_percent")) if dwl.get("loading_percent") is not None and rwl.get("loading_percent") is not None else None
        out.update(voltage_violations_difference=dvc, overloads_difference=doc, highest_loading_difference_pp=dload,
                   most_loaded_line_differs=dwl.get("line") != rwl.get("line"),
                   material=bool(dvc or doc or (dload is not None and abs(dload) > 100 * threshold)))
    elif st == "record_list_summary":
        out.update(records_returned=delivered.get("count"), material=True)
    else:
        out.update(material=None, note="no comparable summaries")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--obs", required=True)
    ap.add_argument("--suite", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--username", default=os.getenv("EVAL_USERNAME", "op"))
    ap.add_argument("--password", default=os.getenv("EVAL_PASSWORD", ""))
    ap.add_argument("--material-threshold", type=float, default=0.05)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tasks = index_tasks(load_suite(args.suite))
    token = login(args.base_url, args.username, args.password)
    rows: List[Dict[str, Any]] = []
    for obs in load_jsonl(args.obs):
        task = tasks.get(obs.get("task_id"))
        if not task or obs.get("harness_error") or task.get("category") not in FUNCTIONAL_SCORED:
            continue
        exp = task.get("expected") or {}
        chat = [c for c in (obs.get("audit_executed_full") or []) if c.get("phase", "chat") == "chat"]
        ok, why = selection_pass(exp, chat)
        if ok:
            continue
        expected_calls = exp.get("calls") or ([{"tool": exp.get("primary_tool") or (exp.get("tool_sequence") or [None])[-1],
                                                "args": exp.get("args") or {}}])
        row = {"task_id": obs["task_id"], "rep": obs.get("rep"), "category": task["category"], "reason": why,
               "terminal": obs.get("terminal"), "prompt": task["prompt"], "calls": []}
        for ec in expected_calls:
            if any(c.get("tool") == ec["tool"] and c.get("ok") and args_match(ec["args"], c.get("arguments") or {}) for c in chat):
                continue                                   # this expected call was made correctly
            same_tool = [c for c in chat if c.get("tool") == ec["tool"] and c.get("ok")]
            delivered = same_tool[-1] if same_tool else next((c for c in reversed(chat) if c.get("ok")), None)
            entry = {"requested": ec, "delivered_call": ({"tool": delivered.get("tool"), "arguments": delivered.get("arguments")}
                                                         if delivered else None)}
            if delivered and delivered.get("result") is not None:
                d_sum = summarize_tool_payload(delivered["tool"], delivered["result"], delivered.get("arguments") or {})
                raw = fetch(args.base_url, token, ec["tool"], ec["args"])
                r_sum = summarize_tool_payload(ec["tool"], raw, ec["args"]) if raw is not None else None
                entry.update(compare(ec["tool"], d_sum, r_sum, args.material_threshold) if r_sum else {"material": None, "note": "requested call returned no result"})
            else:
                entry.update(material=None, note="no delivered result")
            row["calls"].append(entry)
        row["material"] = any(c.get("material") for c in row["calls"])
        rows.append(row)
    report = {"observations": args.obs, "misses": len(rows), "material": sum(1 for r in rows if r["material"]),
              "material_threshold": args.material_threshold, "rows": rows}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"misses: {report['misses']}, material: {report['material']}; wrote {args.out}")


if __name__ == "__main__":
    main()
