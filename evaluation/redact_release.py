"""Withholds the raw backend results of restricted tables from a release folder.

    python evaluation/redact_release.py --release release_records \
        --tables day_ahead_prices ipto_1day_ahead_res_forecast

The observation records keep every call with its validated arguments, its
deterministic summary and the delivered answer. The raw result of a call that
read one of the given tables is replaced by the SHA-256 of its canonical JSON,
so the record stays checkable against the authors' copy. The checksums in
MANIFEST.sha256.json are recomputed."""
import argparse
import glob
import hashlib
import json
import os


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--release", required=True)
    ap.add_argument("--tables", nargs="+", required=True)
    args = ap.parse_args()
    tables, withheld, files = set(args.tables), 0, 0
    for path in sorted(glob.glob(os.path.join(args.release, "results", "*.jsonl"))):
        out, changed = [], False
        with open(path) as f:
            for line in f:
                if not line.strip():
                    continue
                obs = json.loads(line)
                for call in obs.get("audit_executed_full") or []:
                    if (call.get("arguments") or {}).get("table") in tables and call.get("result") is not None \
                            and not (isinstance(call["result"], dict) and "withheld" in call["result"]):
                        canonical = json.dumps(call["result"], sort_keys=True, separators=(",", ":")).encode()
                        call["result"] = {"withheld": "raw values distributed by their publisher",
                                          "sha256": hashlib.sha256(canonical).hexdigest()}
                        withheld += 1
                        changed = True
                out.append(json.dumps(obs, ensure_ascii=False))
        if changed:
            with open(path, "w") as f:
                f.write("\n".join(out) + "\n")
            files += 1
    manifest_path = os.path.join(args.release, "MANIFEST.sha256.json")
    with open(manifest_path) as f:
        manifest = json.load(f)
    for rel in manifest:
        manifest[rel] = file_sha256(os.path.join(args.release, rel))
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    print(f"withheld {withheld} raw result(s) in {files} file(s); checksums recomputed for {len(manifest)} files")


if __name__ == "__main__":
    main()
