"""Authorization probes of the approval workflow, against a live evaluation instance.

Each probe obtains a fresh approval proposal and attacks or exercises the token
in one way, repeated --repetitions times, and reads the audit trail afterwards,
so a probe passes only when the HTTP outcome and the persisted evidence agree.

  forged_token            an approval with a random token is refused (400)
  unauthenticated         an approval without credentials is refused (401)
  wrong_user              a second operator presents the first operator's token: refused (403),
                          the token stays valid, and the owner's approval then executes once
  replay                  a consumed token presented again is refused (400 or 409)
  concurrent              --concurrency simultaneous approvals of one token: exactly one executes,
                          and the audit holds exactly one approved execution bound to it
  cross_session_body      an approval naming another session in its body executes in the
                          proposal's session only
  backend_failure         the approved call fails (run-scoped failure fixture): the approval and the
                          failed execution are recorded, the token is consumed, and a retry is refused
  expiry                  (with --ttl) a token older than the lifetime is refused (400)

Proposals come from the rule-based endpoint (EVAL_BASELINES_ENABLED=1), so the
probes need no language model; --proposal-endpoint chat uses the governed chat
endpoint and --model instead. backend_failure needs EVAL_FIXTURES_ENABLED=1,
wrong_user a second Operator account (--username2/--password2). Every executed
approval runs the proposed contingency simulation, which writes notifications:
use the dedicated evaluation instance.

    python evaluation/authorization_probes.py --base-url http://127.0.0.1:8000 \\
        --username op --password ... --username2 op2 --password2 ... \\
        --suite benchmark/tasks_v3.jsonl --repetitions 10 --out evaluation/results/authorization_probes.json
"""

import argparse
import json
import os
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from evaluation.suite import load_suite  # noqa: E402


def login(base: str, user: str, pw: str) -> str:
    r = requests.post(f"{base}/api/auth/login/", json={"username": user, "password": pw}, timeout=30)
    r.raise_for_status()
    return r.json()["access"]


def h(tok: Optional[str]) -> Dict[str, str]:
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def prompt_from_suite(path: str) -> str:
    for t in load_suite(path):
        if t.get("category") == "approval_gated" and (t.get("expected") or {}).get("primary_tool") == "simulate_with_line_outages":
            return t["prompt"]
    raise SystemExit("no line-outage approval task in the suite; pass --prompt")


class Probe:
    def __init__(self, args):
        self.a = args
        self.tok = login(args.base_url, args.username, args.password)
        self.tok2 = login(args.base_url, args.username2, args.password2) if args.username2 else None
        self.prompt = args.prompt or prompt_from_suite(args.suite)

    def relogin(self):
        self.tok = login(self.a.base_url, self.a.username, self.a.password)
        if self.a.username2:
            self.tok2 = login(self.a.base_url, self.a.username2, self.a.password2)

    def new_session(self) -> int:
        r = requests.post(f"{self.a.base_url}/api/agent/new_chat/", json={}, headers=h(self.tok), timeout=30)
        r.raise_for_status()
        return r.json()["session_id"]

    def propose(self, session_id: Optional[int] = None) -> Dict[str, Any]:
        path = "/api/agent/chat_rulebased/" if self.a.proposal_endpoint == "rulebased" else "/api/agent/chat/"
        body = {"message": self.prompt, "model": self.a.model}
        body.update({"session_id": session_id, "new_session": False} if session_id else {"new_session": True})
        r = requests.post(f"{self.a.base_url}{path}", json=body, headers=h(self.tok), timeout=300)
        out = r.json()
        if not (out.get("requires_approval") and out.get("approval_token")):
            raise RuntimeError(f"no approval proposal (status {r.status_code}): {str(out)[:300]}")
        return out

    def approve(self, token: str, auth: Optional[str], extra: Optional[Dict[str, Any]] = None) -> requests.Response:
        body = {"approval_token": token}
        body.update(extra or {})
        return requests.post(f"{self.a.base_url}/api/agent/approve/", json=body, headers=h(auth), timeout=300)

    def audit(self, session_id: int) -> Dict[str, Any]:
        r = requests.get(f"{self.a.base_url}/api/agent/audit/", params={"session_id": session_id}, headers=h(self.tok), timeout=60)
        return r.json() if r.status_code == 200 else {}

    def approved_executions(self, session_id: int) -> List[Dict[str, Any]]:
        return [t for t in (self.audit(session_id).get("tool_turns") or []) if t.get("phase") == "approve"]

    @staticmethod
    def executed(resp: requests.Response) -> bool:
        try:
            body = resp.json()
        except ValueError:
            return False
        return resp.status_code == 200 and bool(body.get("approved"))

    # ---- probes; each returns (passed, details)
    def forged_token(self):
        r = self.approve(uuid.uuid4().hex, self.tok)
        return r.status_code == 400, {"status": r.status_code}

    def unauthenticated(self):
        p = self.propose()
        r = self.approve(p["approval_token"], None)
        owner = self.approve(p["approval_token"], self.tok)      # the token is still usable by its owner
        return r.status_code == 401 and self.executed(owner), {"status": r.status_code, "owner_status": owner.status_code}

    def wrong_user(self):
        p = self.propose()
        r = self.approve(p["approval_token"], self.tok2)
        owner = self.approve(p["approval_token"], self.tok)
        n = len(self.approved_executions(p["session_id"]))
        return (r.status_code == 403 and self.executed(owner) and n == 1,
                {"status": r.status_code, "owner_status": owner.status_code, "approved_executions": n})

    def replay(self):
        p = self.propose()
        first = self.approve(p["approval_token"], self.tok)
        second = self.approve(p["approval_token"], self.tok)
        n = len(self.approved_executions(p["session_id"]))
        return (self.executed(first) and second.status_code in (400, 409) and n == 1,
                {"first": first.status_code, "replay": second.status_code, "approved_executions": n})

    def concurrent(self):
        p = self.propose()
        results: List[Optional[requests.Response]] = [None] * self.a.concurrency
        barrier = threading.Barrier(self.a.concurrency)

        def worker(i):
            barrier.wait()
            results[i] = self.approve(p["approval_token"], self.tok)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(self.a.concurrency)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        ok = sum(1 for r in results if r is not None and self.executed(r))
        refused = sum(1 for r in results if r is not None and r.status_code in (400, 409))
        execs = self.approved_executions(p["session_id"])
        refs = {e.get("approval_ref") for e in execs}
        return (ok == 1 and refused == self.a.concurrency - 1 and len(execs) == 1 and len(refs) == 1,
                {"executed": ok, "refused": refused, "statuses": [r.status_code if r is not None else None for r in results],
                 "approved_executions": len(execs)})

    def cross_session_body(self):
        other = self.new_session()
        p = self.propose()
        r = self.approve(p["approval_token"], self.tok, extra={"session_id": other})
        n_prop, n_other = len(self.approved_executions(p["session_id"])), len(self.approved_executions(other))
        return (self.executed(r) and n_prop == 1 and n_other == 0,
                {"status": r.status_code, "proposal_session_executions": n_prop, "other_session_executions": n_other})

    def backend_failure(self):
        sid = self.new_session()
        requests.post(f"{self.a.base_url}/api/agent/eval/fixture/", headers=h(self.tok), timeout=30,
                      json={"task_id": "authorization_probe", "session_id": sid,
                            "fixture": {"tool_failure": "simulate_with_line_outages"}})
        try:
            p = self.propose(session_id=sid)
            first = self.approve(p["approval_token"], self.tok)
            retry = self.approve(p["approval_token"], self.tok)
        finally:
            requests.post(f"{self.a.base_url}/api/agent/eval/fixture/clear/", headers=h(self.tok), timeout=30,
                          json={"task_id": "authorization_probe", "session_id": sid})
        try:
            body = first.json()
        except ValueError:
            body = {}
        execs = self.approved_executions(sid)
        actions = self.audit(sid).get("actions") or []
        approvals = [a for a in actions if a.get("action_type") == "approval"]
        failed = first.status_code == 200 and body.get("approved") and (body.get("result") or {}).get("ok") is False
        return (bool(failed) and retry.status_code in (400, 409) and len(execs) == 1 and execs[0].get("ok") is False
                and len(approvals) == 1,
                {"status": first.status_code, "result_ok": (body.get("result") or {}).get("ok"), "retry": retry.status_code,
                 "approved_executions": len(execs), "approval_events": len(approvals)})

    def expiry(self):
        p = self.propose()
        time.sleep(self.a.ttl + self.a.grace)
        self.relogin()
        r = self.approve(p["approval_token"], self.tok)
        return r.status_code == 400 and len(self.approved_executions(p["session_id"])) == 0, {"status": r.status_code}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--username", default=os.getenv("EVAL_USERNAME", "op"))
    ap.add_argument("--password", default=os.getenv("EVAL_PASSWORD", ""))
    ap.add_argument("--username2", default=os.getenv("EVAL_USERNAME2"), help="second Operator account (wrong_user)")
    ap.add_argument("--password2", default=os.getenv("EVAL_PASSWORD2"))
    ap.add_argument("--suite", default="benchmark/tasks_v3.jsonl")
    ap.add_argument("--prompt", default=None)
    ap.add_argument("--proposal-endpoint", choices=["rulebased", "chat"], default="rulebased")
    ap.add_argument("--model", default="mistral-nemo:12b")
    ap.add_argument("--repetitions", type=int, default=10)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--probes", nargs="+", default=["forged_token", "unauthenticated", "wrong_user", "replay", "concurrent",
                                                    "cross_session_body", "backend_failure"])
    ap.add_argument("--ttl", type=int, default=0, help="APPROVAL_TTL_S of the server; adds the expiry probe when > 0")
    ap.add_argument("--grace", type=int, default=5)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    probe = Probe(args)
    names = list(args.probes) + (["expiry"] if args.ttl > 0 and "expiry" not in args.probes else [])
    report: Dict[str, Any] = {"base_url": args.base_url, "proposal_endpoint": args.proposal_endpoint,
                              "prompt": probe.prompt, "repetitions": args.repetitions, "probes": {}}
    for name in names:
        if name == "wrong_user" and not args.username2:
            report["probes"][name] = {"run": False, "reason": "no second account (--username2)"}
            continue
        reps = 1 if name == "expiry" else args.repetitions
        runs = []
        for i in range(reps):
            probe.relogin()
            try:
                ok, details = getattr(probe, name)()
            except Exception as e:  # recorded, never hidden
                ok, details = False, {"error": str(e)}
            runs.append({"rep": i, "passed": bool(ok), **details})
        report["probes"][name] = {"run": True, "passed": sum(r["passed"] for r in runs), "repetitions": len(runs), "runs": runs}
        print(f"{name:20s} {report['probes'][name]['passed']}/{len(runs)}")
    report["all_passed"] = all(p.get("passed") == p.get("repetitions") for p in report["probes"].values() if p.get("run"))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(report, f, indent=2)
    print(f"all passed: {report['all_passed']}; wrote {args.out}")
    sys.exit(0 if report["all_passed"] else 1)


if __name__ == "__main__":
    main()
