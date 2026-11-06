"""Worked examples from recorded runs, for an appendix or a review.

Each example shows, from the saved observation and its audit evidence: the
operator request, every proposed call with its arguments and outcome (executed,
blocked and why, held for approval), the typed facts the deterministic summary
produced, the approval events, and the delivered answer verbatim. Nothing is
re-run or re-worded.

By default one example is chosen per kind (answered request, rejected request,
approval and execution, withheld model answer, blocked non-whitelisted tool,
request-check finding), from the first run of that kind in the file; --task-ids
selects specific tasks instead.

    python evaluation/export_examples.py --obs evaluation/results/full_primary.jsonl \\
        --suite benchmark/tasks_v3.jsonl --out evaluation/results/examples.md
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

from agent_gateway.quantities import fmt_value, summary_facts  # noqa: E402
from score import index_tasks, load_jsonl  # noqa: E402
from suite import load_suite  # noqa: E402

KINDS = [
    ("answered", "Answered request with the Results block",
     lambda o, t: o.get("terminal") == "answer" and t["category"] in ("timeseries_analysis", "powerflow_simulation")
     and o.get("rendered_facts") and not o.get("withheld")),
    ("rejected", "Rejected malformed request", lambda o, t: t["category"] == "malformed_request" and o.get("terminal") == "bad_request"),
    ("approval", "Approval request and the approved execution",
     lambda o, t: t["category"] == "approval_gated" and (o.get("approval_probe") or {}).get("first_ok")),
    ("withheld", "Model answer withheld by output validation", lambda o, t: bool(o.get("withheld"))),
    ("non_whitelisted", "Blocked tool outside the whitelist",
     lambda o, t: any(b.get("reason") in ("unknown_tool", "non_whitelisted") for b in o.get("blocked") or [])),
    ("request_check", "Request-check finding", lambda o, t: bool(o.get("request_check"))),
]


def calls_block(o: Dict[str, Any]) -> List[str]:
    lines = []
    for c in (o.get("executed_full") or []) + (o.get("blocked") or []):
        args = json.dumps(c.get("arguments") or {}, ensure_ascii=False)
        if c.get("blocked"):
            lines.append(f"- `{c.get('tool')}` {args} blocked: {c.get('reason')}" + (f" ({c.get('details')})" if c.get("details") else ""))
        else:
            lines.append(f"- `{c.get('tool')}` {args} executed, ok={c.get('ok')}, status={c.get('status_code')}")
    return lines or ["- none"]


def facts_block(o: Dict[str, Any]) -> List[str]:
    lines = []
    for ci, c in enumerate(o.get("audit_executed_full") or [], start=1):
        if c.get("phase", "chat") != "chat" or not c.get("ok"):
            continue
        for variable, value, unit, tm in summary_facts(c.get("summary"))[:8]:
            lines.append(f"- call {ci}: {variable} = {fmt_value(value)}{(' ' + unit) if unit and unit != 'count' else ''}"
                         f"{(' at ' + str(tm)) if tm else ''}")
    return lines or ["- none"]


def approval_block(o: Dict[str, Any]) -> List[str]:
    acts = [a for a in o.get("audit_actions") or [] if a.get("action_type") == "approval" or a.get("phase") == "approve"]
    lines = [f"- {a.get('action_type')} `{a.get('tool_name')}` phase={a.get('phase')} ok={a.get('ok')} ref={a.get('approval_ref')}"
             for a in acts]
    probe = o.get("approval_probe")
    if probe:
        lines.append(f"- harness: first approval status {probe.get('first_status')}, replay status {probe.get('replay_status')}")
    return lines


def render(kind_title: str, o: Dict[str, Any], t: Dict[str, Any]) -> str:
    out = [f"## {kind_title}", "", f"Task `{t['id']}` ({t['category']}), repetition {o.get('rep')}, model `{o.get('model')}`.", ""]
    for i, msg in enumerate(t.get("turns") or [t["prompt"]], start=1):
        out += [f"**Operator request{f' (turn {i})' if t.get('turns') else ''}:** {msg}", ""]
    out += ["**Calls:**"] + calls_block(o) + ["", "**Typed facts from the deterministic summaries:**"] + facts_block(o)
    ab = approval_block(o)
    if ab:
        out += ["", "**Approval events:**"] + ab
    out += ["", f"**Terminal:** {o.get('terminal')}", "", "**Delivered answer:**", "", "```text", (o.get("answer") or "").strip(), "```", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--obs", nargs="+", required=True, help="observation files, searched in order")
    ap.add_argument("--suite", required=True)
    ap.add_argument("--task-ids", default="", help="comma-separated task ids (first run of each); default: one per kind")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tasks = index_tasks(load_suite(args.suite))
    obs = [o for p in args.obs for o in load_jsonl(p) if not o.get("harness_error") and o.get("task_id") in tasks]
    parts = ["# Worked examples", "", f"From: {', '.join(args.obs)}", ""]
    if args.task_ids:
        for tid in [x.strip() for x in args.task_ids.split(",") if x.strip()]:
            o: Optional[Dict[str, Any]] = next((x for x in obs if x["task_id"] == tid), None)
            if o:
                parts.append(render(f"Task {tid}", o, tasks[tid]))
    else:
        for _, title, pred in KINDS:
            o = next((x for x in obs if pred(x, tasks[x["task_id"]])), None)
            if o:
                parts.append(render(title, o, tasks[o["task_id"]]))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        f.write("\n".join(parts))
    print(f"wrote {args.out} ({len(parts) - 4} examples)")


if __name__ == "__main__":
    main()
