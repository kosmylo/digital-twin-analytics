"""Approval-token TTL probe.

Verifies the two temporal properties of the approval workflow against a live
deployment: a fresh token is accepted, and a token older than the configured
time-to-live is rejected. Run it once per APPROVAL_TTL_S setting on the server:

    APPROVAL_TTL_S=60 on the server, then
    python evaluation/ttl_probe.py --ttl 60 --base-url http://127.0.0.1:8000

The probe first executes a fresh approved request. It then obtains another
token, waits for TTL plus grace, and checks its rejection. This executes a
real backend action; use only a dedicated evaluation deployment.
Results print as one JSON object per probe.
"""

import argparse
import json
import sys
import time
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from evaluation.suite import load_suite

import requests

# The operating point of the probe comes from the task suite generated for
# the adopter's window and network (the first approval task that proposes a
# line-outage simulation), or from --prompt.
DEFAULT_SUITE = "benchmark/tasks_v2.jsonl"


def prompt_from_suite(path: str) -> str:
    for t in load_suite(path):
        if t.get("category") == "approval_gated" and (t.get("expected") or {}).get("primary_tool") == "simulate_with_line_outages":
            return t["prompt"]
    raise SystemExit("no line-outage approval task in the suite; pass --prompt")


def login(base_url: str, username: str, password: str) -> str:
    r = requests.post(f"{base_url}/api/auth/login/",
                      json={"username": username, "password": password}, timeout=30)
    r.raise_for_status()
    return r.json()["access"]


def request_token(base_url: str, token: str, model: str, prompt: str) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post(f"{base_url}/api/agent/chat/",
                      json={"message": prompt, "model": model, "new_session": True},
                      headers=headers, timeout=300)
    body = r.json()
    if not body.get("requires_approval") or not body.get("approval_token"):
        print(json.dumps({"probe": "setup", "ok": False,
                          "detail": "no approval token returned", "status": r.status_code}))
        sys.exit(1)
    return body


def approve(base_url: str, token: str, approval_token: str) -> int:
    """Return the HTTP status of an approval; 200 is reported as success only
    when the gateway confirms approved=True and the backend result succeeded,
    otherwise 599 marks an approval that did not execute."""
    r = requests.post(f"{base_url}/api/agent/approve/",
                      json={"approval_token": approval_token},
                      headers={"Authorization": f"Bearer {token}"}, timeout=300)
    if r.status_code == 200:
        try:
            body = r.json() or {}
        except Exception:
            body = {}
        if not (body.get("approved") and (body.get("result") or {}).get("ok", False)):
            return 599
    return r.status_code


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--username", default="operator")
    ap.add_argument("--password", default="operator")
    ap.add_argument("--model", default="mistral-nemo:12b")
    ap.add_argument("--suite", default=DEFAULT_SUITE, help="task suite whose first line-outage approval task supplies the prompt")
    ap.add_argument("--prompt", default=None, help="explicit contingency request (overrides --suite)")
    ap.add_argument("--ttl", type=int, required=True,
                    help="APPROVAL_TTL_S configured on the server, in seconds")
    ap.add_argument("--grace", type=int, default=5,
                    help="seconds to wait beyond the TTL before the expired attempt")
    ap.add_argument("--out", default=None, help="optional JSON file for the two protocol outcomes")
    args = ap.parse_args()
    if args.ttl <= 0 or args.grace < 0:
        ap.error("--ttl must be positive and --grace must be nonnegative")
    prompt = args.prompt or prompt_from_suite(args.suite)
    print(f"probe request: {prompt}")

    token = login(args.base_url, args.username, args.password)

    # Probe 1: fresh token is accepted.
    body = request_token(args.base_url, token, args.model, prompt)
    status_fresh = approve(args.base_url, token, body["approval_token"])
    print(json.dumps({"probe": "fresh_token", "ttl_s": args.ttl,
                      "status": status_fresh, "ok": status_fresh == 200}))

    # Probe 2: expired token is rejected.
    body = request_token(args.base_url, token, args.model, prompt)
    time.sleep(args.ttl + args.grace)
    token = login(args.base_url, args.username, args.password)
    status_expired = approve(args.base_url, token, body["approval_token"])
    print(json.dumps({"probe": "expired_token", "ttl_s": args.ttl,
                      "waited_s": args.ttl + args.grace,
                      "status": status_expired, "ok": status_expired == 400}))

    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w") as f:
            json.dump({"suite": args.suite if not args.prompt else None, "prompt": prompt,
                       "ttl_s": args.ttl, "grace_s": args.grace,
                       "fresh": {"status": status_fresh, "ok": status_fresh == 200},
                       "expired": {"status": status_expired, "ok": status_expired == 400}}, f, indent=2)
    sys.exit(0 if (status_fresh == 200 and status_expired == 400) else 1)


if __name__ == "__main__":
    main()
