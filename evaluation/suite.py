"""Load a task suite and validate it against benchmark/task_schema.json.

    python -m evaluation.suite benchmark/tasks_v2.jsonl

The harness and the scorer call load_suite() at start and refuse an invalid
suite, so edited task files (other networks, line indices, absent dates) are
checked before any run.
"""
import json
import os
import sys
from typing import Any, Dict, List

import jsonschema

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMA_PATH = os.path.join(ROOT, "benchmark", "task_schema.json")


def load_suite(path: str, validate: bool = True) -> List[Dict[str, Any]]:
    with open(path) as f:
        tasks = [json.loads(line) for line in f if line.strip()]
    if validate:
        with open(SCHEMA_PATH) as f:
            schema = json.load(f)
        validator = jsonschema.Draft7Validator(schema)
        errors = []
        for i, t in enumerate(tasks):
            for e in validator.iter_errors(t):
                errors.append(f"task {t.get('id', i)}: {e.message}")
        ids = [t.get("id") for t in tasks]
        dup = {x for x in ids if ids.count(x) > 1}
        if dup:
            errors.append(f"duplicate task ids: {sorted(dup)}")
        if errors:
            raise SystemExit("task suite invalid against benchmark/task_schema.json:\n  " + "\n  ".join(errors[:50]))
    return tasks


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m evaluation.suite <tasks.jsonl>")
    ts = load_suite(sys.argv[1])
    from collections import Counter
    print(f"{len(ts)} tasks valid; categories: {dict(Counter(t['category'] for t in ts))}")
