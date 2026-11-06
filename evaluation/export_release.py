"""Assemble the records of a campaign into one folder for a public archive.

Collected: every observation, metrics, per-run, violations and probe file of
the results directory, the adjudication decisions, the task suite, a copy of
the run matrix with credentials removed, and an environment record (code
version, Python packages, platform, CPU and GPU, and for every model of the
matrix the Ollama model details: digest, parameter size, quantization and
template). A manifest lists every file with its SHA-256 checksum. Secrets are
never copied: the matrix password is replaced, and no .env file is read.

    python evaluation/export_release.py --results-dir evaluation/results \\
        --matrix evaluation/configs/run_matrix_local.yaml --suite benchmark/tasks_v3.jsonl \\
        --adjudications evaluation/results/adjudications.json --ollama-url http://127.0.0.1:11434 \\
        --out release_records
"""

import argparse
import glob
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List

import requests
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PATTERNS = ("*.jsonl", "*.json", "*.tex", "*.md", "*.csv")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_version() -> Dict[str, Any]:
    def run(*cmd):
        try:
            return subprocess.check_output(cmd, cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()
        except Exception:
            return None
    return {"commit": run("git", "rev-parse", "HEAD"), "describe": run("git", "describe", "--tags", "--always", "--dirty"),
            "dirty": bool(run("git", "status", "--porcelain"))}


def packages() -> Dict[str, str]:
    from importlib import metadata
    return {d.metadata["Name"]: d.version for d in metadata.distributions() if d.metadata.get("Name")}


def gpus() -> List[str]:
    try:
        out = subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                                      stderr=subprocess.DEVNULL, text=True)
        return [l.strip() for l in out.splitlines() if l.strip()]
    except Exception:
        return []


def ollama_models(url: str, names: List[str]) -> Dict[str, Any]:
    out = {}
    try:
        tags = {m.get("name"): m for m in (requests.get(f"{url.rstrip('/')}/api/tags", timeout=30).json().get("models") or [])}
    except Exception as e:
        return {"error": str(e)}
    for n in names:
        entry: Dict[str, Any] = {"digest": (tags.get(n) or {}).get("digest"), "size": (tags.get(n) or {}).get("size")}
        try:
            show = requests.post(f"{url.rstrip('/')}/api/show", json={"model": n}, timeout=60).json()
            entry.update(details=show.get("details"), parameters=show.get("parameters"), template=show.get("template"),
                         model_info={k: v for k, v in (show.get("model_info") or {}).items() if "context_length" in k or "parameter_count" in k})
        except Exception as e:
            entry["error"] = str(e)
        out[n] = entry
    return out


def redact_matrix(path: str) -> Dict[str, Any]:
    with open(path) as f:
        m = yaml.safe_load(f)
    if isinstance(m.get("credentials"), dict):
        m["credentials"] = {"username": m["credentials"].get("username"), "password": "<redacted>"}
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results-dir", default="evaluation/results")
    ap.add_argument("--matrix", required=True)
    ap.add_argument("--suite", required=True)
    ap.add_argument("--adjudications", nargs="*", default=[])
    ap.add_argument("--ollama-url", default=None, help="model server, for the model details of the environment record")
    ap.add_argument("--extra", nargs="*", default=[], help="further files to include (for example a measurement export)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if os.path.exists(args.out) and os.listdir(args.out):
        raise SystemExit(f"{args.out} exists and is not empty; choose a new folder")
    os.makedirs(os.path.join(args.out, "results"), exist_ok=True)
    copied = []
    for pat in PATTERNS:
        for p in sorted(glob.glob(os.path.join(args.results_dir, pat))):
            dst = os.path.join(args.out, "results", os.path.basename(p))
            shutil.copy2(p, dst)
            copied.append(dst)
    for p in [args.suite] + list(args.adjudications) + list(args.extra):
        dst = os.path.join(args.out, os.path.basename(p))
        shutil.copy2(p, dst)
        copied.append(dst)
    matrix = redact_matrix(args.matrix)
    with open(os.path.join(args.out, "run_matrix_redacted.yaml"), "w") as f:
        yaml.safe_dump(matrix, f, sort_keys=False)
    copied.append(os.path.join(args.out, "run_matrix_redacted.yaml"))
    models = sorted({(matrix.get("models") or {}).get("primary")} | set((matrix.get("models") or {}).get("cross_model") or []) - {None})
    env = {"created_utc": datetime.now(timezone.utc).isoformat(), "code": git_version(), "python": sys.version,
           "platform": platform.platform(), "cpu_count": os.cpu_count(), "gpus": gpus(), "packages": packages(),
           "models": ollama_models(args.ollama_url, models) if args.ollama_url else "not recorded (no --ollama-url)",
           "server_settings": {"defaults": matrix.get("server_defaults"),
                               "per_entry": {r["name"]: r.get("server") for r in matrix.get("runs") or [] if r.get("server")}}}
    with open(os.path.join(args.out, "environment.json"), "w") as f:
        json.dump(env, f, indent=2, default=str)
    copied.append(os.path.join(args.out, "environment.json"))
    manifest = {os.path.relpath(p, args.out): sha256(p) for p in copied}
    with open(os.path.join(args.out, "MANIFEST.sha256.json"), "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    print(f"{len(manifest)} files in {args.out}; checksums in MANIFEST.sha256.json")


if __name__ == "__main__":
    main()
