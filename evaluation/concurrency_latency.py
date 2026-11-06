"""Concurrency latency experiment.

Issues benchmark requests from N concurrent clients against the running stack and
reports throughput and the median and 95th percentile latency, decomposed into
every instrumented component of a request: language-model calls, prompt
building, the pre-dispatch governance checks, backend tool calls,
summarization, output validation and rendering, and audit writes. The server
reports its total time inside the view; the remainder inside the server is
reported as other server time and the difference to the client's wall clock as
transport and framework time, so the components account for the whole request.

The measurements describe the supplied deployment and workload. This script
does not assume an inference-queuing pattern or validate the correctness of
each analytical answer; terminal classes and individual records are retained.

Usage:
    python evaluation/concurrency_latency.py \
        --base-url http://127.0.0.1:8000 \
        --username operator --password operator \
        --model mistral-nemo:12b \
        --clients 1 2 4 8 \
        --requests-per-client 15 \
        --out evaluation/results/concurrency.json
"""

import argparse
import json
import os
import sys
import statistics
import threading
import time
from typing import Any, Dict, List

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from evaluation.suite import load_suite

# The workload comes from the task suite generated for the adopter's window
# and network (prompts of the functional categories below), so dates and identifiers follow the configured workload.
# The adopter must still establish coverage and inspect terminal outcomes.
DEFAULT_SUITE = "benchmark/tasks_v2.jsonl"
DEFAULT_CATEGORIES = "timeseries_analysis,network_topology,powerflow_simulation,notification_retrieval"


def prompts_from_suite(path: str, categories: str):
    """A deterministic interleaving of the requested categories: one prompt of
    each category in turn, in the order given, while entries remain (categories
    have unequal sizes, so the sequence is interleaved, not equal-weight
    balanced). Every client and every level uses the same construction. Returns
    (task_id, prompt) pairs; the composition is printed and saved with the results."""
    from suite import load_suite
    cats = [c.strip() for c in categories.split(",") if c.strip()]
    by_cat = {c: [] for c in cats}
    for t in load_suite(path):
        if t.get("category") in by_cat:
            by_cat[t["category"]].append((t["id"], t["prompt"]))
    if not any(by_cat.values()):
        raise SystemExit("no prompts of the requested categories in the suite")
    out, i = [], 0
    while any(len(v) > i for v in by_cat.values()):
        for c in cats:
            if len(by_cat[c]) > i:
                out.append(by_cat[c][i])
        i += 1
    return out


def classify(payload):
    """Terminal class of one response, read from the API: completed answer,
    deterministic diagnostic, approval request, or error."""
    if payload.get("requires_approval"):
        return "approval_request"
    trace = payload.get("trace") or {}
    reason = trace.get("auto_final_reason") or ""
    if payload.get("error_code") or payload.get("error"):
        return "error"
    if reason in {
        "incomplete_timeseries", "no_data", "no_data_404", "no_data_404_dedup",
        "backend_failure", "service_unavailable", "service_unavailable_dedup",
        "bad_request_400", "bad_request_400_dedup", "router_backend_failure", "no_result",
    } or reason.startswith("explained_rejection:"):
        return "diagnostic"
    if trace.get("final"):
        return "completed"
    return "other"


def login(base_url, u, p):
    r = requests.post(f"{base_url}/api/auth/login/", json={"username": u, "password": p}, timeout=30)
    r.raise_for_status()
    return r.json()["access"]


def pct(values: List[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * q
    f = int(k)
    c = min(f + 1, len(s) - 1)
    if f == c:
        return s[f]
    return s[f] * (c - k) + s[c] * (k - f)


# Instrumented components of a governed request (agent_gateway/views.py). The
# legacy governance_ms (pre-dispatch checks plus the output step) is kept for
# comparison with earlier runs; the decomposition uses the separate keys.
COMPONENTS = ("llm_ms", "prompt_build_ms", "governance_dispatch_ms", "summarization_ms", "output_validation_ms",
              "audit_write_ms")


def client_worker(base_url, token, model, n, results, idx, prompts):
    local = []
    for i in range(n):
        task_id, prompt = prompts[(idx + i) % len(prompts)]
        t0 = time.time()
        try:
            r = requests.post(
                f"{base_url}/api/agent/chat/",
                json={"message": prompt, "model": model, "new_session": True},
                headers={"Authorization": f"Bearer {token}"},
                timeout=300,
            )
            wall = (time.time() - t0) * 1000
            payload = r.json()
            timings = payload.get("trace", {}).get("timings", {})

            def tsum(key):
                v = timings.get(key)
                return float(sum(v)) if isinstance(v, list) else (float(v) if isinstance(v, (int, float)) else 0.0)
            backend = sum((c.get("duration_ms") or 0) for c in (payload.get("trace") or {}).get("tool_calls", []) if isinstance(c, dict))
            parts = {k: tsum(k) for k in COMPONENTS}
            server = tsum("server_ms")
            local.append({
                "wall_ms": wall,
                "llm_ms": sum(timings.get("llm_ms", []) or [0]),
                "governance_ms": sum(timings.get("governance_ms", []) or [0]),
                **{k: v for k, v in parts.items() if k not in ("llm_ms",)},
                "server_ms": server,
                "other_server_ms": max(0.0, server - sum(parts.values()) - backend) if server else None,
                "transport_ms": max(0.0, wall - server) if server else None,
                "ok": r.status_code == 200,
                "http_status": r.status_code,
                "terminal": classify(payload),
                "task_id": task_id, "worker": idx, "request_index": i,
                "backend_ms": sum((c.get("duration_ms") or 0) for c in (payload.get("trace") or {}).get("tool_calls", []) if isinstance(c, dict)),
                "prompt": prompt,
            })
        except Exception as e:
            local.append({"wall_ms": (time.time() - t0) * 1000, "error": str(e), "ok": False})
    results[idx] = local


def run_level(base_url, token, model, clients, per_client, prompts) -> Dict[str, Any]:
    results: Dict[int, List[Dict[str, Any]]] = {}
    threads = []
    t_start = time.time()
    for idx in range(clients):
        t = threading.Thread(target=client_worker,
                             args=(base_url, token, model, per_client, results, idx, prompts))
        threads.append(t)
        t.start()
    for t in threads:
        t.join()
    elapsed = time.time() - t_start

    flat = [r for lst in results.values() for r in lst]
    ok = [r for r in flat if r.get("ok")]
    completed = [r for r in ok if r.get("terminal") == "completed"]

    def summary(rows):
        out = {}
        for key in ("wall_ms", "server_ms", "llm_ms", "prompt_build_ms", "governance_dispatch_ms", "backend_ms",
                    "summarization_ms", "output_validation_ms", "audit_write_ms", "other_server_ms", "transport_ms",
                    "governance_ms"):
            vals = [r[key] for r in rows if r.get(key) is not None]
            out[key] = {"p50": round(pct(vals, 0.5), 1), "p95": round(pct(vals, 0.95), 1),
                        "mean": round(statistics.mean(vals), 1) if vals else None, "n": len(vals)}
        return out

    from collections import Counter
    return {
        "clients": clients,
        "requests": len(flat),
        "http_ok": len(ok),
        "terminal_counts": dict(Counter(r.get("terminal", "error") for r in flat)),
        "throughput_rps": round(len(ok) / elapsed, 3) if elapsed > 0 else None,
        # Final non-diagnostic responses only. This is a terminal class, not
        # an independent assertion that the analytical answer is correct.
        "completed": summary(completed),
        "all_http_ok": summary(ok),
        "records": flat,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--username", default="operator")
    ap.add_argument("--password", default="operator")
    ap.add_argument("--model", default="mistral-nemo:12b")
    ap.add_argument("--clients", type=int, nargs="+", default=[1, 2, 4, 8])
    ap.add_argument("--requests-per-client", type=int, default=15)
    ap.add_argument("--out", default="evaluation/results/concurrency.json")
    ap.add_argument("--suite", default=DEFAULT_SUITE, help="task suite supplying the workload prompts")
    ap.add_argument("--categories", default=DEFAULT_CATEGORIES, help="categories of the suite used as workload")
    args = ap.parse_args()
    if any(c <= 0 for c in args.clients) or args.requests_per_client <= 0:
        ap.error("client counts and requests per client must be positive")
    prompts = prompts_from_suite(args.suite, args.categories)
    from collections import Counter
    cat_of = {t["id"]: t["category"] for t in __import__("suite").load_suite(args.suite)}
    print(f"workload: {len(prompts)} prompts from {args.suite}, deterministically interleaved in order: {args.categories}; "
          f"composition per full sequence: {dict(Counter(cat_of[tid] for tid, _ in prompts))}")

    levels = []
    for c in args.clients:
        # fresh token per level to avoid access-token expiry between long levels
        token = login(args.base_url, args.username, args.password)
        print(f"running {c} concurrent client(s), {args.requests_per_client} req each ...")
        level = run_level(args.base_url, token, args.model, c, args.requests_per_client, prompts)
        levels.append(level)
        comp = level["completed"]
        print(f"  throughput {level['throughput_rps']} rps; completed {comp['wall_ms']['n']}/{level['requests']}; "
              f"wall p50 {comp['wall_ms']['p50']} ms, p95 {comp['wall_ms']['p95']} ms; "
              f"governance p95 {comp['governance_ms']['p95']} ms; terminals {level['terminal_counts']}")

    import os
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    # every individual request record goes to a JSONL next to the summary
    rec_path = (args.out[:-5] if args.out.endswith(".json") else args.out) + ".requests.jsonl"
    with open(rec_path, "w") as f:
        for lvl in levels:
            for r in lvl["records"]:
                f.write(json.dumps({"clients": lvl["clients"], **r}) + "\n")
    for lvl in levels:
        lvl.pop("records", None)
    with open(args.out, "w") as f:
        json.dump({"model": args.model, "suite": args.suite, "categories": args.categories,
                   "sequence": [tid for tid, _ in prompts],
                   "population": "completed = final non-diagnostic responses, not independently verified task success; all_http_ok includes diagnostics and approval requests",
                   "records_file": rec_path, "levels": levels}, f, indent=2)
    print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
