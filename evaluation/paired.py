"""Paired task-level capability differences between two configurations.

    python evaluation/paired.py --a evaluation/results/full_primary_3rep.jsonl --b evaluation/results/b1_ungoverned.jsonl \
        --suite benchmark/tasks_v2.jsonl --metric task_success --endpoint conservative \
        --categories timeseries_analysis,notification_retrieval,network_topology,powerflow_simulation,multi_step_workflow \
        --expected-reps 3 --out evaluation/results/paired_full_vs_b1.json

Every observation of each file is scored by the released scorer and receives
one outcome record, including observations that fail before the normal
outcome (harness errors, duplicates, failed fixture activation, missing
evidence), which count as failures. Per task, the pass rate of the metric is
computed over that task's repetitions in each configuration, and the paired
difference a minus b is averaged over the tasks present in both files.
Uncertainty is a task-cluster bootstrap: tasks are resampled with
replacement and the repetitions of a task travel together, so repeated runs of
the same task are never treated as independent draws.

Endpoints for task_success: "conservative" counts a pending adjudication as
not confirmed, "confirmed" excludes pending observations from the task's
rate, and "adjudicated" applies the resolutions of --adjudications. Each file
must hold one configuration, and the task and repetition sets are validated
against --expected-reps; every exclusion is reported.
"""
import argparse
import json
import os
import random
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from score import config_key, index_tasks, score  # noqa: E402
from suite import load_suite  # noqa: E402

METRICS = ("task_success", "tool_selection", "answer_correctness", "numeric_grounding", "joint_invariant")


def outcomes(path, tasks, metric, endpoint, adjudications):
    obs = [json.loads(l) for l in open(path) if l.strip()]
    configs = {config_key(o.get("config")) for o in obs}
    if len(configs) != 1:
        raise SystemExit(f"{path}: expected one configuration per file, found {len(configs)}")
    res = score(obs, tasks, adjudications=adjudications if endpoint == "adjudicated" else None)
    runs = res["per_run"]
    by_task = defaultdict(list)
    excluded = {"pending": 0, "not_applicable": 0}
    for r in runs:
        v = r.get(metric)
        if metric == "task_success" and v is None:
            if endpoint == "confirmed":
                excluded["pending"] += 1
                continue
            v = False  # conservative: pending counts as not confirmed
        if v is None:
            excluded["not_applicable"] += 1
            continue
        by_task[r["task_id"]].append(1.0 if v else 0.0)
    return {t: (sum(v) / len(v), len(v)) for t, v in by_task.items()}, excluded, configs.pop(), len(obs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--suite", required=True)
    ap.add_argument("--metric", default="task_success", choices=METRICS)
    ap.add_argument("--endpoint", default="conservative", choices=("conservative", "confirmed", "adjudicated"))
    ap.add_argument("--adjudications", default=None, help="resolved adjudications JSON (required for --endpoint adjudicated)")
    ap.add_argument("--categories", default="")
    ap.add_argument("--expected-reps", type=int, default=None, help="repetitions every task must have in both files")
    ap.add_argument("--resamples", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=20260814)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.resamples < 100:
        raise SystemExit("--resamples must be at least 100")
    if args.endpoint == "adjudicated" and not args.adjudications:
        raise SystemExit("--endpoint adjudicated requires --adjudications")
    adj = json.load(open(args.adjudications)) if args.adjudications else None

    tasks = index_tasks(load_suite(args.suite))
    keep = {c.strip() for c in args.categories.split(",") if c.strip()}
    if keep:
        tasks = {k: t for k, t in tasks.items() if t.get("category") in keep}
    ra, exa, cfg_a, n_a = outcomes(args.a, tasks, args.metric, args.endpoint, adj)
    rb, exb, cfg_b, n_b = outcomes(args.b, tasks, args.metric, args.endpoint, adj)
    common = sorted(set(ra) & set(rb))
    missing_a, missing_b = sorted(set(tasks) - set(ra)), sorted(set(tasks) - set(rb))
    if not common:
        raise SystemExit("no task with a scorable outcome in both files; nothing to compare")
    short = [t for t in common if args.expected_reps and (ra[t][1] != args.expected_reps or rb[t][1] != args.expected_reps)]
    diffs = [ra[t][0] - rb[t][0] for t in common]
    mean = 100 * sum(diffs) / len(diffs)
    rng = random.Random(args.seed)
    boots = sorted(100 * sum(sample) / len(sample) for sample in
                   ([diffs[rng.randrange(len(diffs))] for _ in diffs] for _ in range(args.resamples)))
    lo, hi = boots[int(0.025 * len(boots))], boots[int(0.975 * len(boots)) - 1]
    report = {
        "metric": args.metric, "endpoint": args.endpoint, "seed": args.seed, "resamples": args.resamples,
        "a": {"file": args.a, "config": json.loads(cfg_a), "observations": n_a, "excluded": exa},
        "b": {"file": args.b, "config": json.loads(cfg_b), "observations": n_b, "excluded": exb},
        "tasks_compared": len(common), "tasks_missing_in_a": missing_a, "tasks_missing_in_b": missing_b,
        "tasks_with_unexpected_repetitions": short,
        "mean_difference_points": round(mean, 1), "ci95_points": [round(lo, 1), round(hi, 1)],
        "per_task": {t: {"a": round(ra[t][0], 3), "b": round(rb[t][0], 3), "reps_a": ra[t][1], "reps_b": rb[t][1]} for t in common},
    }
    text = json.dumps(report, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)
    print(text if not args.out else f"{report['metric']} ({report['endpoint']}): {report['mean_difference_points']} points, "
          f"95% {report['ci95_points']}, {len(common)} tasks -> {args.out}")


if __name__ == "__main__":
    main()
