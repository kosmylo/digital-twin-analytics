"""Execute the configured campaign; server configuration remains an explicit step.

Run one compatible server-setting group at a time. Offline score/table phases
never require a live server. --only selects run/score entries, not global tables.
Substitution happens within parsed argv tokens, so spaces in paths/credentials
are preserved and no shell is used. EVAL_USERNAME/EVAL_PASSWORD override the
matrix credentials; password values are redacted in the printed commands.
"""
import argparse
import os
import re
import shlex
import subprocess
import sys

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def substitute(text, ctx):
    def replace(match):
        key = match.group(1)
        if key not in ctx:
            raise ValueError(f"unknown matrix placeholder: {{{key}}}")
        return str(ctx[key])
    return PLACEHOLDER.sub(replace, str(text))


def command_argv(template, ctx):
    # Parse the template, not an interpolated command: credentials stay one value.
    argv = [substitute(token, ctx) for token in shlex.split(template)]
    if not argv:
        raise ValueError("empty matrix command")
    if argv[0] in ("python", "python3"):
        argv[0] = sys.executable
    return argv


def printable(argv):
    shown = list(argv)
    for i, token in enumerate(shown):
        if token in ("--password", "--password2") and i + 1 < len(shown):
            shown[i + 1] = "<redacted>"
        elif token.startswith("--password=") or token.startswith("--password2="):
            shown[i] = token.split("=", 1)[0] + "=<redacted>"
    return shlex.join(shown)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--matrix", default=os.path.join(ROOT, "evaluation", "configs", "run_matrix.yaml"))
    ap.add_argument("--only", action="append", default=[], help="select run/score entries (repeatable)")
    ap.add_argument("--phase", choices=["run", "score", "tables", "all"], default="all")
    ap.add_argument("--dry-run", action="store_true", help="print redacted commands without executing or creating outputs")
    ap.add_argument("--assume-server-configured", action="store_true",
                    help="acknowledge the displayed settings; this does not change or verify the server")
    args = ap.parse_args()
    if args.only and args.phase == "tables":
        ap.error("--only selects run/score entries; use --phase tables without --only after collecting the required metrics")
    with open(args.matrix) as f:
        matrix = yaml.safe_load(f)
    if not isinstance(matrix, dict) or not isinstance(matrix.get("runs"), list):
        ap.error("matrix must contain a runs list")
    creds = matrix.get("credentials") or {}
    models = matrix.get("models") or {}
    ctx = {
        "suite": matrix["suite"], "base_url": matrix["base_url"],
        "results": matrix.get("results_dir", "evaluation/results"),
        "username": os.environ.get("EVAL_USERNAME", creds.get("username", "")),
        "password": os.environ.get("EVAL_PASSWORD", creds.get("password", "")),
        "username2": os.environ.get("EVAL_USERNAME2", creds.get("username2", "")),
        "password2": os.environ.get("EVAL_PASSWORD2", creds.get("password2", "")),
        "primary": models["primary"],
        "matrix": os.path.relpath(os.path.abspath(args.matrix), ROOT),
        "ollama_url": matrix.get("ollama_url", ""),
        "snapshot": matrix.get("snapshot", "data/snapshot"),
    }
    # Periods and criteria of the offline analyses (analysis block of the matrix).
    for key, value in (matrix.get("analysis") or {}).items():
        ctx[f"analysis_{key}"] = value
    for index, model in enumerate(models.get("cross_model", [])):
        ctx[f"cross_model_{index}"] = model
    known = [entry["name"] for entry in matrix["runs"]]
    if len(known) != len(set(known)):
        ap.error("run names must be unique")
    unknown = set(args.only) - set(known)
    if unknown:
        ap.error(f"unknown entries: {sorted(unknown)}")
    entries = [entry for entry in matrix["runs"] if not args.only or entry["name"] in args.only]
    needs_run = args.phase in ("run", "all")
    defaults = matrix.get("server_defaults") or {}
    settings = {entry["name"]: {**defaults, **(entry.get("server") or {})} for entry in entries}
    # One acknowledgment must not imply that incompatible server settings all hold.
    distinct = {tuple(sorted((k, str(v)) for k, v in settings[e["name"]].items()))
                for e in entries if e.get("run")}
    if needs_run and not args.dry_run and len(distinct) > 1:
        ap.error("selected runs require different server settings; select one compatible group with --only, configure/restart the server, then acknowledge it")
    if needs_run and not args.dry_run and (not ctx["username"] or not ctx["password"]):
        ap.error("set credentials in your private matrix or EVAL_USERNAME/EVAL_PASSWORD")
    if not args.dry_run:
        os.makedirs(os.path.join(ROOT, ctx["results"]), exist_ok=True)

    def execute(template, local):
        try:
            argv = command_argv(template, local)
        except ValueError as exc:
            ap.error(str(exc))
        print(f"$ {printable(argv)}", flush=True)
        if not args.dry_run:
            rc = subprocess.call(argv, cwd=ROOT)
            if rc:
                raise SystemExit(f"command failed ({rc}); campaign stopped")

    if args.phase != "tables":
        for entry in entries:
            try:
                local = dict(ctx, name=entry["name"], reps=entry.get("reps", 1),
                             model=substitute(entry.get("model", ctx["primary"]), ctx))
            except ValueError as exc:
                ap.error(str(exc))
            print(f"\n## {entry['name']}: {entry.get('purpose', '')}")
            if needs_run and entry.get("run"):
                required = settings[entry["name"]]
                if required:
                    print("Required server settings (configure/recreate the instance yourself):")
                    for key, value in sorted(required.items()):
                        print(f"  {key}={value}")
                    if not args.assume_server_configured and not args.dry_run:
                        raise SystemExit("configure the server, then repeat with --assume-server-configured; offline --phase score needs no acknowledgment")
                if matrix.get("before_each_run"):
                    execute(matrix["before_each_run"], local)
                execute(entry["run"], local)
            if args.phase in ("score", "all") and entry.get("score"):
                score_cmd = entry["score"]
                # Decisions on pending adjudications, recorded by the authors as
                # adjudications_<entry>.json in the results folder, enter every scoring.
                decisions = os.path.join(str(local.get("results", "")), f"adjudications_{entry['name']}.json")
                if os.path.exists(decisions) and "--adjudications" not in score_cmd:
                    score_cmd = score_cmd.rstrip() + f" --adjudications {decisions}"
                execute(score_cmd, local)
    if args.phase == "tables" or (args.phase == "all" and not args.only):
        for command in matrix.get("tables") or []:
            execute(command, ctx)
    elif args.phase == "all" and args.only:
        print("Global tables skipped for selected runs; use --phase tables after their input metrics exist.")


if __name__ == "__main__":
    main()
