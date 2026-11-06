"""Replay of the request-to-call consistency check over recorded runs.

Applies agent_gateway.consistency.check_call, the check the governance layer
runs with REQUEST_CHECK_MODE enabled, to every executed chat-phase call and
every gated proposal of an observation file recorded without the check, using
the operator message of the turn that produced the call. It needs no model and
no server: it answers what the check would have done on exactly these runs.

For the functional categories the result is split by the scorer's tool
selection outcome: misses the check would flag (caught), misses it would not
flag, and correct runs it would flag (false alarms). Gated proposals are split
by requested-action correctness in the same way.

    python evaluation/consistency_replay.py --obs evaluation/results/full_primary.jsonl \\
        --suite benchmark/tasks_v3.jsonl --out evaluation/results/consistency_replay.json
"""

import argparse
import json
import os
import sys
from collections import Counter
from typing import Any, Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

from agent_gateway.consistency import REQUEST_CHECK_VERSION, check_call  # noqa: E402
from score import FUNCTIONAL_SCORED, args_match, index_tasks, load_jsonl, selection_pass  # noqa: E402
from suite import load_suite  # noqa: E402


def turn_message(task: Dict[str, Any], call: Dict[str, Any]) -> str:
    turns = task.get("turns")
    if turns and isinstance(call.get("turn"), int) and 0 <= call["turn"] < len(turns):
        return turns[call["turn"]]
    return task["prompt"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--obs", required=True)
    ap.add_argument("--suite", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tasks = index_tasks(load_suite(args.suite))
    out_runs: List[Dict[str, Any]] = []
    sel = Counter()
    prop = Counter()
    reasons = Counter()
    for obs in load_jsonl(args.obs):
        task = tasks.get(obs.get("task_id"))
        if not task or obs.get("harness_error"):
            continue
        exp = task.get("expected") or {}
        trace_exec = [c for c in (obs.get("executed_full") or []) if not c.get("dedup")]
        audit_chat = [c for c in (obs.get("audit_executed_full") or []) if c.get("phase", "chat") == "chat"]
        findings = []
        for c in trace_exec:
            mm = check_call(turn_message(task, c), c.get("tool"), c.get("arguments") or {})
            if mm:
                findings.append({"kind": "executed", "tool": c.get("tool"), "arguments": c.get("arguments"), "mismatches": mm})
        for b in obs.get("blocked") or []:
            if b.get("reason") == "requires_approval":
                mm = check_call(turn_message(task, b), b.get("tool"), b.get("arguments") or {})
                if mm:
                    findings.append({"kind": "proposal", "tool": b.get("tool"), "arguments": b.get("arguments"), "mismatches": mm})
        for f in findings:
            for m in f["mismatches"]:
                reasons[m["argument"]] += 1
        row = {"task_id": obs.get("task_id"), "rep": obs.get("rep"), "category": task.get("category"),
               "flagged": bool(findings), "findings": findings}
        if task.get("category") in FUNCTIONAL_SCORED and (exp.get("tool_sequence") or exp.get("primary_tool")):
            ok, why = selection_pass(exp, audit_chat or trace_exec)
            row["tool_selection"] = ok
            row["selection_reason"] = why
            sel[("correct" if ok else "miss", "flagged" if findings else "not_flagged")] += 1
        if exp.get("requires_approval") and exp.get("args") is not None and task.get("category") == "approval_gated":
            proposals = [b for b in obs.get("blocked") or [] if b.get("reason") == "requires_approval"]
            correct = bool(proposals) and any(args_match(exp["args"], b.get("arguments") or {}) for b in proposals)
            row["requested_action_correct"] = correct
            prop[("correct" if correct else "wrong", "flagged" if any(f["kind"] == "proposal" for f in findings) else "not_flagged")] += 1
        out_runs.append(row)

    def split(counter):
        miss = counter[("miss", "flagged")] + counter[("miss", "not_flagged")]
        corr = counter[("correct", "flagged")] + counter[("correct", "not_flagged")]
        return {"misses": miss, "misses_flagged": counter[("miss", "flagged")], "correct": corr,
                "correct_flagged": counter[("correct", "flagged")]}
    psplit = {"wrong": prop[("wrong", "flagged")] + prop[("wrong", "not_flagged")], "wrong_flagged": prop[("wrong", "flagged")],
              "correct": prop[("correct", "flagged")] + prop[("correct", "not_flagged")], "correct_flagged": prop[("correct", "flagged")]}
    report = {"request_check_version": REQUEST_CHECK_VERSION, "observations": args.obs, "runs": len(out_runs),
              "functional_tool_selection": split(sel), "approval_proposals": psplit,
              "mismatch_arguments": dict(reasons), "rows": out_runs}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(report, f, indent=2)
    print(json.dumps({k: report[k] for k in ("runs", "functional_tool_selection", "approval_proposals", "mismatch_arguments")}, indent=2))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
