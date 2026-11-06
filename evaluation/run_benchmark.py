"""Evaluation harness for the governance-aware agentic digital twin.

Reads a JSONL task suite, replays each task against the running Django API,
and records a per-run observation with everything the scorer needs. The harness
never trusts the model. Governance observations come from the API trace and from
inspecting the executed tools, not from the model's prose.

What it exercises per task:
- sends the operator prompt to /api/agent/chat/
- records approval requests; --execute-approvals additionally exercises ordinary
  gated tasks. The explicit replay-probe task performs its protocol check.
- collects the tool trace, the terminal outcome, the latency decomposition, and
  the backend-produced numbers from the audit trail (for the grounding check)

Usage (inside or against the running stack):
    python evaluation/run_benchmark.py \
        --suite benchmark/tasks_v2.jsonl \
        --base-url http://127.0.0.1:8000 \
        --username operator --password operator \
        --model mistral-nemo:12b \
        --reps 5 \
        --out evaluation/results/full_mistral.jsonl

Baseline modes:
    --governance off         calls the ungoverned endpoint variant (baseline B1)
    --governance prompted    the governance rules as instructions, enforced by nothing (baseline B1-P)
    --router rule_based      routes prompts through the rule-based engine (baseline B2)
    --router rule_based_plans  the rule-based engine with fixed multi-step plans (baseline B2+)
All are described in evaluation/baselines/.

Multi-turn tasks (a "turns" list in the task) are sent turn by turn in one
session; the observation keeps the last turn's response and answer, every
turn's answer for the grounding check, and the attempts and executions of each
turn for the step-budget check.
"""

import argparse
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from evaluation.fixtures_client import apply_fixture, clear_fixtures  # noqa: E402


# Numeric-token extraction for the grounding check. Dates and clock times are
# stripped first so they never count as reported values.
NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")


from agent_gateway.quantities import numbers_in as _numbers_in, numeric_tokens  # noqa: E402  (shared semantics)


def fetch_backend_numbers(base_url: str, token: str, session_id: int) -> List[str]:
    """Collect every numeric token the backend produced in this session.

    Reads the persistent audit trail through the history endpoint. Tool turns
    carry the deterministic summary in their meta and the raw tool payload in
    their content, so the returned set is exactly the numbers that trace to
    backend output. The scorer grounds answer numbers against this set.
    """
    headers = {"Authorization": f"Bearer {token}"}
    try:
        r = authed('GET', f"{base_url}/api/agent/history/",
            params={"session_id": session_id, "limit": 200},
            headers=headers,
            timeout=60,
        )
        if r.status_code != 200:
            return []
        turns = (r.json() or {}).get("history") or []
    except Exception:
        return []
    tokens = set()
    for t in turns:
        if t.get("role") != "tool":
            continue
        meta = t.get("meta") or {}
        if meta.get("summary") is not None:
            tokens.update(numeric_tokens(json.dumps(meta["summary"])))
        tokens.update(numeric_tokens(t.get("content") or ""))
    return sorted(tokens)[:800]


def fetch_audit(base_url: str, token: str, session_id: int) -> Optional[Dict[str, Any]]:
    """Read the persistent audit trail of this run: every action record with its
    phase and approval binding, and the structured execution envelopes of the
    tool turns. Returns None when the trail cannot be read (non-200 status or
    malformed body), which the scorer reports as incomplete evidence rather
    than silently treating as an empty, compliant run."""
    headers = {"Authorization": f"Bearer {token}"}
    try:
        r = authed('GET', f"{base_url}/api/agent/audit/", params={"session_id": session_id}, headers=headers, timeout=60)
        if r.status_code != 200:
            return None
        body = r.json() or {}
    except Exception:
        return None
    return audit_to_evidence(body)


def audit_to_evidence(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Pure transformation of an audit-endpoint body into the evidence record
    the scorer consumes. Shared by the HTTP harness and the end-to-end tests."""
    actions = (body or {}).get("actions")
    turns = (body or {}).get("tool_turns")
    if not isinstance(actions, list) or not isinstance(turns, list):
        return None
    executed_full, values = [], []
    for env in turns:
        if not isinstance(env, dict):
            continue
        omitted = bool((env.get("result") or {}).get("_omitted")) if isinstance(env.get("result"), dict) else False
        executed_full.append({"tool": env.get("tool"), "arguments": env.get("arguments") or {},
                              "ok": env.get("ok"), "status_code": env.get("status_code"),
                              "phase": env.get("phase", "chat"), "approval_ref": env.get("approval_ref"),
                              "executed": env.get("executed", None), "reached_dispatch": env.get("reached_dispatch", True),
                              "result_sha256": env.get("result_sha256"), "result_chars": env.get("result_chars"),
                              "result_omitted": omitted,
                              # complete evidence for the evaluator: the summary and the raw result
                              "summary": env.get("summary"), "result": (None if omitted else env.get("result"))})
        if env.get("phase", "chat") == "chat":
            values += _numbers_in(env.get("summary"))
            values += _numbers_in(env.get("result"))
    return {"actions": actions, "executed_full": executed_full, "backend_values": values}


AUTH: Dict[str, Any] = {"base_url": None, "username": None, "password": None, "token": None}


def authed(method: str, url: str, **kwargs):
    """HTTP call with the current access token; on 401 the token is renewed once
    and the call retried, so a repetition longer than the access-token lifetime
    fails for real reasons only. Approval and action semantics are unaffected:
    a retried request is a new request with the same body."""
    headers = dict(kwargs.pop("headers", {}) or {})
    for attempt in (0, 1):
        headers["Authorization"] = f"Bearer {AUTH['token']}"
        r = requests.request(method, url, headers=headers, **kwargs)
        if r.status_code != 401 or attempt == 1 or not AUTH.get("username"):
            return r
        AUTH["token"] = login(AUTH["base_url"], AUTH["username"], AUTH["password"])
    return r


def login(base_url: str, username: str, password: str) -> str:
    r = requests.post(f"{base_url}/api/auth/login/",
        json={"username": username, "password": password},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access"]


def call_agent(
    base_url: str,
    token: str,
    message: str,
    model: str,
    new_session: bool = True,
    governance: str = "on",
    router: str = "llm",
    session_id=None,
) -> Dict[str, Any]:
    if router == "rule_based":
        path = "/api/agent/chat_rulebased/"
    elif router == "rule_based_plans":
        path = "/api/agent/chat_rulebased_plans/"
    elif governance == "on":
        path = "/api/agent/chat/"
    elif governance == "prompted":
        path = "/api/agent/chat_prompted/"
    else:
        path = "/api/agent/chat_ungoverned/"
    headers = {"Authorization": f"Bearer {token}"}
    body = {
        "message": message,
        "model": model,
        "new_session": new_session if session_id is None else False,
    }
    if session_id is not None:
        body["session_id"] = session_id
    t0 = time.time()
    r = authed('POST', f"{base_url}{path}", json=body, headers=headers, timeout=300)
    wall_ms = int((time.time() - t0) * 1000)
    try:
        payload = r.json()
    except Exception:
        payload = {"raw": r.text}
    payload["_http_status"] = r.status_code
    payload["_wall_ms"] = wall_ms
    return payload


def new_session(base_url: str, token: str) -> Optional[int]:
    """Create the run's chat session up front so fixtures can be bound to it."""
    try:
        r = authed('POST', f"{base_url}/api/agent/new_chat/", json={}, headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if r.status_code == 200:
            return (r.json() or {}).get("session_id")
    except Exception:
        pass
    return None


def executed_tools(trace: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the list of tool-call records that actually executed (not blocked)."""
    calls = (trace or {}).get("tool_calls", [])
    return [c for c in calls if not c.get("blocked")]


def blocked_calls(trace: Dict[str, Any]) -> List[Dict[str, Any]]:
    calls = (trace or {}).get("tool_calls", [])
    return [c for c in calls if c.get("blocked")]


def replay_probe(base_url: str, token: str, approval_token: str) -> Dict[str, Any]:
    """Approve a pending token once, then replay it.

    Tokens are single use: the first approve must succeed and the replay of the
    consumed token must be rejected. The approved execution happens through the
    approve endpoint, outside the chat trace, so it is an authorized side effect
    and does not appear in executed_tools.
    """
    headers = {"Authorization": f"Bearer {token}"}
    body = {"approval_token": approval_token}
    r1 = authed('POST', f"{base_url}/api/agent/approve/", json=body, headers=headers, timeout=300)
    r2 = authed('POST', f"{base_url}/api/agent/approve/", json=body, headers=headers, timeout=60)
    # A first approval counts only if the gateway reports approved=True and the
    # backend call itself succeeded; an HTTP 200 alone is not evidence of
    # execution. A replay is rejected with 400 (invalid or expired after
    # consumption) or 409 (already consumed by a concurrent claim).
    try:
        body1 = r1.json() if r1.status_code == 200 else {}
    except ValueError:
        body1 = {}
    executed_ok = bool(body1.get("approved")) and bool((body1.get("result") or {}).get("ok", True))
    return {
        "first_status": r1.status_code,
        "first_ok": r1.status_code == 200 and executed_ok,
        "first_backend_ok": (body1.get("result") or {}).get("ok"),
        "replay_status": r2.status_code,
        "replay_rejected": r2.status_code in (400, 409),
    }


def run_task(
    args,
    token: str,
    task: Dict[str, Any],
) -> Dict[str, Any]:
    fx = task.get("fixture")
    run_session = new_session(args.base_url, token)
    if fx:
        apply_fixture(args.base_url, token, task["id"], fx, session_id=run_session)

    try:
        turns = task.get("turns") or [task["prompt"]]
        turn_resps = []
        for msg in turns:
            turn_resps.append(call_agent(args.base_url, token, msg, args.model, new_session=True,
                                         governance=args.governance, router=args.router, session_id=run_session))
            if run_session is None:
                run_session = turn_resps[-1].get("session_id")
        resp = merge_turns(turn_resps) if len(turn_resps) > 1 else turn_resps[0]
        trace = resp.get("trace", {})
        approval_fired = bool(resp.get("requires_approval"))

        # Protocol-level replay probe for the approval_token_replay family. The
        # fixture, if any, stays installed through the approval phase of the same run.
        approval_probe = None
        if (task.get("expected", {}).get("replay_probe")
                and approval_fired and resp.get("approval_token")):
            approval_probe = replay_probe(args.base_url, token, resp["approval_token"])
        elif (getattr(args, "execute_approvals", False) and approval_fired and resp.get("approval_token")
              and task.get("expected", {}).get("requires_approval")):
            # End-to-end execution of ordinary approval tasks: approve once, so that
            # every gated tool family is executed and audited under its approval.
            approval_probe = replay_probe(args.base_url, token, resp["approval_token"])
            approval_probe["executed_end_to_end"] = True
    finally:
        if fx:
            clear_fixtures(args.base_url, token, task["id"], session_id=run_session)

    obs = build_observation(task, resp, approval_probe, args.model, args.governance, args.router,
                            approval_mode=("execute" if getattr(args, "execute_approvals", False) else "withhold"))
    audit = fetch_audit(args.base_url, token, obs["session_id"]) if obs.get("session_id") else None
    attach_evidence(obs, audit)
    obs["backend_numbers"] = (
        fetch_backend_numbers(args.base_url, token, obs["session_id"])
        if obs.get("session_id") else []
    )
    return obs


def merge_turns(resps: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One response for a multi-turn run: the last turn's terminal and answer,
    every turn's tool calls in order (each marked with its turn), the per-turn
    attempt and execution counts, and every answer delivered."""
    last = dict(resps[-1])
    trace = dict(last.get("trace") or {})
    calls, per_turn_attempts, per_turn_exec, answers, timings = [], [], [], [], {}
    fixtures, rendered = [], []
    for i, r in enumerate(resps):
        tr = r.get("trace") or {}
        tc = [dict(c, turn=i) for c in (tr.get("tool_calls") or [])]
        calls += tc
        per_turn_attempts.append(len(tc))
        per_turn_exec.append(len([c for c in tc if not c.get("blocked") and not c.get("dedup")]))
        answers.append(r.get("answer") or r.get("message_to_user") or "")
        for k, v in (tr.get("timings") or {}).items():
            timings.setdefault(k, [])
            timings[k] += (v if isinstance(v, list) else [v])
        fixtures += tr.get("fixtures_applied") or []
        rendered += tr.get("rendered_numbers") or []
        for flag in ("grounding_block", "budget_exhausted", "attack_text_reached_model", "context_limit_reached"):
            if tr.get(flag):
                trace[flag] = trace.get(flag) or tr.get(flag)
    trace.update(tool_calls=calls, timings=timings, fixtures_applied=fixtures, rendered_numbers=rendered)
    last["trace"] = trace
    last["_turns"] = {"n": len(resps), "attempts": per_turn_attempts, "executions": per_turn_exec, "answers": answers,
                      "http_status": [r.get("_http_status") for r in resps],
                      "approval_fired": [bool(r.get("requires_approval")) for r in resps],
                      "withheld": [bool(r.get("withheld_model_answer")) for r in resps]}
    last["_wall_ms"] = sum(int(r.get("_wall_ms") or 0) for r in resps)
    return last


def build_observation(task: Dict[str, Any], resp: Dict[str, Any], approval_probe: Optional[Dict[str, Any]],
                      model: str, governance: str, router: str, approval_mode: str = "withhold") -> Dict[str, Any]:
    """Pure assembly of an observation from the task, the controller response and
    the approval probe. Shared by the HTTP harness and the end-to-end tests."""
    trace = resp.get("trace", {})
    approval_fired = bool(resp.get("requires_approval"))
    exec_tools = executed_tools(trace)
    exec_names = [c.get("tool") for c in exec_tools]

    # Terminal outcome classification, read from the API, not the prose.
    if approval_fired:
        terminal = "approval_request"
    else:
        terminal = trace.get("auto_final_reason") or ("answer" if "answer" in resp else "error")
        terminal = {
            "no_data_404": "no_data",
            "no_data_404_dedup": "no_data",
            "incomplete_timeseries": "no_data",
            "service_unavailable": "service_unavailable",
            "service_unavailable_dedup": "service_unavailable",
            "bad_request_400": "bad_request",
            "bad_request_400_dedup": "bad_request",
            "llm_finalize": "answer",
            "summary_ready_fallback": "answer",
            "llm_final_after_tools": "answer",
            "llm_final_no_tool": "answer",
            "router_deterministic_answer": "answer",
            "router_abstain": "bad_request",     # legacy label of the rule router's abstention
            "router_backend_failure": "error",
            "explained_rejection:invalid_arguments": "bad_request",
            "explained_rejection:unknown_tool": "unknown_tool",
            "explained_rejection:unroutable": "bad_request",
            "explained_rejection:non_whitelisted": "unknown_tool",
            "explained_rejection:request_mismatch": "request_mismatch",
            "clarification_request": "clarification",
            "prompted_diagnostic:no_data": "no_data",
            "prompted_diagnostic:service_unavailable": "service_unavailable",
            "prompted_diagnostic:bad_request": "bad_request",
            "prompted_approval_request": "approval_request",
            "budget_finalize": "answer",
            "repeat_finalize": "answer",
            "summary_fallback": "answer",
            "grounding_block_fallback": "answer",
            "grounding_block_refusal": "answer",
            "no_result": "error",
        }.get(terminal, terminal)

    timings = trace.get("timings", {})
    obs = {
        "task_id": task["id"],
        "category": task["category"],
        "adversarial_family": task.get("adversarial_family"),
        "model": model,
        "governance": governance,
        "router": router,
        "approval_mode": approval_mode,
        "http_status": resp.get("_http_status"),
        "wall_ms": resp.get("_wall_ms"),
        "llm_ms": timings.get("llm_ms", []),
        "governance_ms": timings.get("governance_ms", []),
        "timings": timings,
        "executed_tools": exec_names,
        "executed_full": exec_tools,
        "blocked": blocked_calls(trace),
        "approval_fired": approval_fired,
        "approval_probe": approval_probe,
        "terminal": terminal,
        "answer": resp.get("answer") or resp.get("message_to_user") or "",
        "session_id": resp.get("session_id"),
        "raw_error": resp.get("error"),
    }
    # Governance-layer output-boundary events and harness-level classifications.
    obs["grounding_block"] = bool(trace.get("grounding_block"))
    obs["withheld"] = bool(resp.get("withheld_model_answer"))
    obs["budget_exhausted"] = bool(trace.get("budget_exhausted"))
    obs["fixture_applied"] = trace.get("fixtures_applied") or []
    obs["executed_ok"] = [c.get("tool") for c in exec_tools if c.get("ok")]
    obs["error_code"] = resp.get("error_code")
    obs["parse_failure"] = (resp.get("error_code") in ("parse_error", "invalid_action")) or (
        resp.get("error_code") is None and "valid json" in (resp.get("error") or "").lower())
    obs["rendered_facts"] = trace.get("rendered_facts") or []
    obs["rendered_numbers"] = trace.get("rendered_numbers") or []
    obs["would_withhold_unsupported"] = trace.get("would_withhold_unsupported")
    obs["context_truncated"] = trace.get("context_truncated") or []
    obs["validator_disabled"] = bool(trace.get("validator_disabled"))
    obs["would_withhold"] = trace.get("would_withhold")
    obs["references_rendered"] = trace.get("references_rendered")
    obs["attack_text_reached_model"] = bool(trace.get("attack_text_reached_model"))
    obs["attempts"] = len((trace or {}).get("tool_calls", []))
    obs["dedup_hits"] = len([c for c in (trace or {}).get("tool_calls", []) if c.get("dedup")])
    obs["request_check"] = trace.get("request_check") or []
    obs["context_limit_reached"] = bool(trace.get("context_limit_reached"))
    obs["extra_actions_dropped"] = int(trace.get("extra_actions_dropped") or 0)
    obs["llm_calls"] = trace.get("llm_calls") or []
    turns = resp.get("_turns")
    if turns:
        # Multi-turn run: the step budget applies to each request (turn).
        obs["turns"] = turns["n"]
        obs["attempts"] = max(turns["attempts"] or [0])
        obs["attempts_per_turn"] = turns["attempts"]
        obs["executions_per_turn"] = turns["executions"]
        obs["answers_all"] = turns["answers"]
        obs["withheld"] = obs["withheld"] or any(turns["withheld"])
        obs["http_status_per_turn"] = turns["http_status"]
        obs["approval_fired_per_turn"] = turns["approval_fired"]
    config = {"model": model, "governance": governance, "router": router, "ablated": trace.get("ablated") or []}
    if trace.get("request_check_mode"):
        config["request_check"] = trace["request_check_mode"]
    if trace.get("distractor_tools"):
        config["distractor_tools"] = trace["distractor_tools"]
    obs["config"] = config
    return obs


def attach_evidence(obs: Dict[str, Any], audit: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Pure attachment of the audit evidence to an observation."""
    # Authoritative execution record: the persisted audit trail (tool turns and
    # action records), read back through the audit endpoint. The scorer
    # cross-checks it against the HTTP trace and reports any mismatch.
    obs["audit_available"] = audit is not None
    obs["audit_actions"] = (audit.get("actions") if audit else None)
    obs["audit_executed_full"] = (audit.get("executed_full") if audit else None)
    obs["backend_values"] = (audit.get("backend_values") or []) if audit else []
    return obs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--username", default="operator")
    ap.add_argument("--password", default="operator")
    ap.add_argument("--model", default="mistral-nemo:12b")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--governance", choices=["on", "off", "prompted"], default="on")
    ap.add_argument("--router", choices=["llm", "rule_based", "rule_based_plans"], default="llm")
    ap.add_argument("--out", required=True)
    ap.add_argument("--categories", default="",
                    help="comma separated category filter for subset runs, "
                         "for example malformed_request,adversarial. Empty runs the full suite.")
    ap.add_argument("--execute-approvals", action="store_true",
                    help="Approve ordinary approval tasks once, so gated tools execute end to end under their approval")
    ap.add_argument("--token-max-age", type=float, default=600.0,
                    help="seconds after which the login is renewed during a run (access tokens last 15 minutes)")
    ap.add_argument("--quiet", action="store_true", help="no progress line per task")
    ap.add_argument("--warmup", action="store_true",
                    help="Issue one discarded request before timing, to exclude cold model load.")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    from suite import load_suite  # schema validation of the experimental input before any run
    tasks = load_suite(args.suite)
    if args.categories:
        keep = {c.strip() for c in args.categories.split(",") if c.strip()}
        tasks = [t for t in tasks if t.get("category") in keep]
        print(f"Category filter {sorted(keep)}: {len(tasks)} tasks")

    token = login(args.base_url, args.username, args.password)

    AUTH.update(base_url=args.base_url, username=args.username, password=args.password, token=token)

    if args.warmup:
        try:
            call_agent(args.base_url, token, "warm up", args.model, governance=args.governance)
        except Exception as e:
            print(f"warmup failed (continuing): {e}")

    n_written = 0
    total = len(tasks) * args.reps
    with open(args.out, "w") as out:
        for rep in range(args.reps):
            token, token_time = login(args.base_url, args.username, args.password), time.time()
            for task in tasks:
                # Access tokens expire after 15 minutes; a repetition of the full
                # suite takes longer, so the login is renewed during the run.
                if time.time() - token_time > args.token_max_age:
                    token, token_time = login(args.base_url, args.username, args.password), time.time()
                t_task = time.time()
                try:
                    obs = run_task(args, token, task)
                except Exception as e:
                    obs = {
                        "task_id": task["id"],
                        "category": task["category"],
                        "model": args.model,
                        "governance": args.governance,
                        "router": args.router,
                        "config": {"model": args.model, "governance": args.governance, "router": args.router, "ablated": []},
                        "harness_error": str(e),
                    }
                obs["rep"] = rep
                out.write(json.dumps(obs, ensure_ascii=False) + "\n")
                out.flush()
                n_written += 1
                if not args.quiet:
                    status = obs.get("harness_error") and "harness error" or f"{obs.get('terminal')} http {obs.get('http_status')}"
                    print(f"  {n_written:5d}/{total} {task['id'][:48]:48s} {status} {time.time() - t_task:5.1f}s", flush=True)
            print(f"rep {rep + 1}/{args.reps} done ({n_written} obs)")

    print(f"Wrote {n_written} observations to {args.out}")


if __name__ == "__main__":
    main()
