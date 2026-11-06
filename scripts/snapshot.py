"""Frozen measurement snapshot: export, load, verify, and backend seed.

The evaluation reads its measurements from a snapshot, not from the live
measurement database: the same files are loaded into a separate database for
every campaign and published with the release, so every run, and anyone who
loads the files, reads identical inputs.

export        Reads the measurement tables of data/schema.sql from a source
              database (the live one) for a period and writes one gzipped CSV per
              table and month under <out>/measurements/<table>/<YYYY-MM>.csv.gz,
              with a MANIFEST.json holding, per table, the row counts, the first and
              last timestamp, the sampling interval, the gaps, the null counts, the
              source and licence note, and the SHA-256 of every file's content.
              --notifications also exports the simulation notifications of the
              application database, which the notification tasks read.
load          Creates the tables of data/schema.sql in a target database (with
              --create-db, the database itself), checks every file against the
              manifest, loads it, and verifies the result.
verify        Re-exports every manifest file from the target database and compares
              its checksum, so a load is proven identical to the files.
notifications Adds the simulation notifications of an application database to an
              existing snapshot (when the measurement database is on another
              machine than the application, export there without --notifications).
check-suite   Checks, from the files alone, that the snapshot holds every input a
              task suite reads: each retrieval's series and day, each simulated
              hour's load and mapped generation, the notifications, and the
              forecasting jobs' inputs on the job day.
seed-backend  Replaces the simulation notifications of an evaluation instance's
              application database with the snapshot's, keeping their ids. Run it
              before each campaign entry; approved contingency simulations add
              notifications during a run.

Connections: libpq parameters (--source-dsn, --target-dsn, --backend-dsn, for
example "host=backend_db port=5432 dbname=dta_snapshot user=postgres
password=postgres"), or, when omitted, the DB_* (measurement) and BACKEND_DB_*
(application) variables of the environment, as the application reads them.

    # inside the container of the live instance
    python scripts/snapshot.py export --start 2026-01-01 --end 2026-10-31 --notifications --out data/snapshot
    # into a new database of the compose Postgres, for the evaluation instance
    python scripts/snapshot.py load --snapshot data/snapshot --create-db \\
        --target-dsn "host=backend_db port=5432 dbname=dta_snapshot user=postgres password=postgres"
    python scripts/snapshot.py seed-backend --snapshot data/snapshot --confirm-evaluation-instance
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import re
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

try:  # not needed by check-suite, which reads the files only
    import psycopg2
    from psycopg2 import sql
except ImportError:  # pragma: no cover
    psycopg2 = sql = None

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMA = os.path.join(ROOT, "data", "schema.sql")
# Written by the application's jobs into the application database, never part of the snapshot.
GENERATED = {"day_ahead_total_load_forecast", "n1_day_ahead_classification"}
# The tables the evaluation reads: the time-series targets of the benchmark, the
# operating point of the simulations, the inputs of the two forecasting jobs,
# and the cross-border flows of the balance check. --all-tables exports every
# measurement table of data/schema.sql instead.
EVALUATION_TABLES = ["total_load_actual", "total_load_day_ahead", "generation_forecast_day_ahead",
                     "generation_forecast_windsolar", "actual_generation_per_type", "day_ahead_prices",
                     "hydro_reservoir_storage", "ipto_1day_ahead_res_forecast", "crossborder_flows", "openmeteo"]
NOTIFICATIONS_TABLE = "card_feed_simulationnotification"
SOURCES = {
    "openmeteo": ("Open-Meteo", "CC BY 4.0, weather data by Open-Meteo.com"),
    "day_ahead_prices": ("ENTSO-E Transparency Platform (day-ahead prices of the Hellenic Energy Exchange)",
                         "ENTSO-E Transparency Platform terms of use, primary owner HEnEx"),
}
# Optional: tables that an adopter's sources may not allow to redistribute.
# `withhold` removes their files from a snapshot meant for publication; the
# manifest keeps their row counts and checksums, and `load` and `verify` skip them.
WITHHELD = {
    "day_ahead_prices": "prices belong to the power exchange and are outside ENTSO-E's list of data available for free re-use",
    "ipto_1day_ahead_res_forecast": "IPTO publishes this forecast under its own terms",
}


def source_of(table: str) -> Tuple[str, str]:
    if table in SOURCES:
        return SOURCES[table]
    if table.startswith("ipto_"):
        return ("IPTO", "published by IPTO under its terms of use")
    return ("ENTSO-E Transparency Platform", "ENTSO-E Transparency Platform terms of use")


def files_present(snapshot: str, v: Dict[str, Any]) -> bool:
    return all(os.path.exists(os.path.join(snapshot, e["path"])) for e in v["files"])


# ----------------------------------------------------------------------------
# Connections and schema
# ----------------------------------------------------------------------------
def dsn_from_env(prefix: str) -> str:
    g = lambda k, d: os.environ.get(prefix + k, d)  # noqa: E731
    return (f"host={g('HOST', 'localhost')} port={g('PORT', '5432')} dbname={g('NAME', '')} "
            f"user={g('USER', 'postgres')} password={g('PASSWORD', '')}")


def connect(dsn: str):
    con = psycopg2.connect(dsn)
    with con.cursor() as cur:
        # Fixed output formats, so the same rows always produce the same bytes.
        cur.execute("SET TIME ZONE 'UTC'; SET DateStyle TO 'ISO, YMD'; SET extra_float_digits TO 1;")
    con.commit()
    return con


def describe(dsn: str) -> str:
    """The DSN without its password, for the manifest and the log."""
    return re.sub(r"password=\S*", "password=<redacted>", dsn)


def schema_tables() -> List[str]:
    with open(SCHEMA) as f:
        return re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z0-9_]+)", f.read())


def columns(con, table: str) -> List[str]:
    with con.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s ORDER BY ordinal_position", (table,))
        return [r[0] for r in cur.fetchall()]


def existing_tables(con) -> set:
    with con.cursor() as cur:
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
        return {r[0] for r in cur.fetchall()}


def months(start: date, end: date) -> List[Tuple[str, datetime, datetime]]:
    """(YYYY-MM, from, to) for every month overlapping [start, end], clipped to the period."""
    out, m = [], date(start.year, start.month, 1)
    stop = datetime.combine(end + timedelta(days=1), datetime.min.time())
    while datetime.combine(m, datetime.min.time()) < stop:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        a = max(datetime.combine(m, datetime.min.time()), datetime.combine(start, datetime.min.time()))
        b = min(datetime.combine(nxt, datetime.min.time()), stop)
        out.append((m.strftime("%Y-%m"), a, b))
        m = nxt
    return out


def copy_query(con, table: str, a: datetime, b: datetime, cols: Optional[List[str]] = None) -> str:
    """COPY of the rows of [a, b), with the table's columns in its own order, or
    the given columns in the given order."""
    cols = cols or columns(con, table)
    q = sql.SQL("SELECT {s} FROM {t} WHERE timestamp >= {a} AND timestamp < {b} ORDER BY {o}").format(
        s=sql.SQL(", ").join(sql.Identifier(c) for c in cols), t=sql.Identifier(table), a=sql.Literal(a), b=sql.Literal(b),
        o=sql.SQL(", ").join(sql.Identifier(c) for c in cols))
    return "COPY (" + q.as_string(con) + ") TO STDOUT WITH (FORMAT csv, HEADER true)"


def export_bytes(con, query: str) -> bytes:
    buf = io.BytesIO()
    with con.cursor() as cur:
        cur.copy_expert(query, buf)
    return buf.getvalue()


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def write_gz(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz:
        gz.write(data)


def read_gz(path: str) -> bytes:
    with gzip.open(path, "rb") as f:
        return f.read()


# ----------------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------------
def profile(con, table: str, a: datetime, b: datetime) -> Dict[str, Any]:
    """Sampling interval, gaps and nulls of a table over the period. Gaps are
    counted month by month against that month's own interval, so a series that
    changes interval (hourly to quarter-hourly) is not reported as missing samples."""
    with con.cursor() as cur:
        cur.execute(sql.SQL("SELECT DISTINCT timestamp FROM {t} WHERE timestamp >= %s AND timestamp < %s ORDER BY 1")
                    .format(t=sql.Identifier(table)), (a, b))
        ts = [r[0] for r in cur.fetchall()]
        nulls = {}
        for c in columns(con, table):
            if c == "timestamp":
                continue
            cur.execute(sql.SQL("SELECT count(*) FROM {t} WHERE timestamp >= %s AND timestamp < %s AND {c} IS NULL")
                        .format(t=sql.Identifier(table), c=sql.Identifier(c)), (a, b))
            n = cur.fetchone()[0]
            if n:
                nulls[c] = n
        nulls_by_month: Dict[str, Dict[str, int]] = {}
        for c in nulls:
            cur.execute(sql.SQL("SELECT to_char(timestamp, 'YYYY-MM'), count(*) FROM {t} WHERE timestamp >= %s AND timestamp < %s "
                                "AND {c} IS NULL GROUP BY 1 ORDER BY 1").format(t=sql.Identifier(table), c=sql.Identifier(c)), (a, b))
            nulls_by_month[c] = {m: n for m, n in cur.fetchall()}
    out: Dict[str, Any] = {"distinct_timestamps": len(ts), "nulls": nulls, "nulls_by_month": nulls_by_month}
    if len(ts) < 2:
        return out
    diffs = [(y - x).total_seconds() for x, y in zip(ts, ts[1:])]
    overall = statistics.median(diffs)
    by_month: Dict[str, List[datetime]] = {}
    for x in ts:
        by_month.setdefault(x.strftime("%Y-%m"), []).append(x)
    interval = {}
    for label, mts in sorted(by_month.items()):
        md = [(y - x).total_seconds() for x, y in zip(mts, mts[1:])]
        interval[label] = int(statistics.median(md) if md else overall)
    # A spacing is a gap when it exceeds the local interval, the larger of the
    # median spacings just before and just after it, so a change of interval
    # (hourly to quarter-hourly, even within a month) is never counted as a gap.
    k = 8
    missing_by_month: Dict[str, int] = {}
    for i, d in enumerate(diffs):
        before = diffs[max(0, i - k):i]
        after = diffs[i + 1:i + 1 + k]
        ref = max(statistics.median(before) if before else d, statistics.median(after) if after else d)
        if ref > 0 and d > 1.5 * ref:
            label = (ts[i] + timedelta(seconds=ref)).strftime("%Y-%m")   # the month of the first missing sample
            missing_by_month[label] = missing_by_month.get(label, 0) + int(round(d / ref)) - 1
    missing = sum(missing_by_month.values())
    out.update(first=ts[0].isoformat(), last=ts[-1].isoformat(), interval_seconds=int(overall),
               interval_by_month=interval, coarsest_interval_seconds=max(interval.values()),
               missing_intervals=missing, missing_by_month=missing_by_month,
               largest_gap_hours=round(max(diffs) / 3600.0, 2),
               coverage_percent=round(100.0 * len(ts) / (len(ts) + missing), 2))
    return out


def cmd_export(args) -> None:
    src_dsn = args.source_dsn or dsn_from_env("DB_")
    con = connect(src_dsn)
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    present = existing_tables(con)
    wanted = args.tables or (schema_tables() if args.all_tables else EVALUATION_TABLES)
    missing_tables = [t for t in wanted if t not in present]
    if missing_tables:
        print(f"not in the source database, skipped: {', '.join(missing_tables)}")
    tables = [t for t in wanted if t not in GENERATED and t in present and t not in (args.exclude_tables or [])]
    period = (datetime.combine(start, datetime.min.time()), datetime.combine(end + timedelta(days=1), datetime.min.time()))
    manifest: Dict[str, Any] = {"created_utc": datetime.now(timezone.utc).isoformat(), "source": describe(src_dsn),
                                "period": [args.start, args.end], "timestamps": "UTC, TIMESTAMP without time zone",
                                "format": "gzipped CSV with header, PostgreSQL COPY output; sha256 of the uncompressed content",
                                "tables": {}}
    for table in tables:
        files = []
        for label, a, b in months(start, end):
            data = export_bytes(con, copy_query(con, table, a, b))
            rows = max(0, data.count(b"\n") - 1)
            if rows == 0:
                continue
            rel = f"measurements/{table}/{label}.csv.gz"
            write_gz(os.path.join(args.out, rel), data)
            files.append({"path": rel, "month": label, "from": a.isoformat(), "to": b.isoformat(), "rows": rows, "sha256": sha256(data)})
        if not files:
            continue
        src, lic = source_of(table)
        manifest["tables"][table] = {"source": src, "licence_note": lic, "rows": sum(f["rows"] for f in files),
                                     "profile": profile(con, table, *period), "files": files}
        p = manifest["tables"][table]["profile"]
        print(f"{table:42s} rows {manifest['tables'][table]['rows']:8d}  interval {p.get('interval_seconds', '-')!s:>7}s  "
              f"missing {p.get('missing_intervals', '-')!s:>5}  nulls {sum(p['nulls'].values()) if p['nulls'] else 0}")
        if p.get("missing_by_month"):
            print(f"{'':42s} missing by month: " + ", ".join(f"{k} {v}" for k, v in p["missing_by_month"].items()))
        if p.get("nulls"):
            print(f"{'':42s} nulls by column: " + ", ".join(f"{k} {v}" for k, v in p["nulls"].items()))
            partial = {c: m for c, m in (p.get("nulls_by_month") or {}).items() if sum(m.values()) < p["distinct_timestamps"]}
            for c, m in partial.items():
                print(f"{'':42s}   {c}: " + ", ".join(f"{k} {v}" for k, v in m.items()))
    if args.notifications:
        manifest["notifications"] = export_notifications(args.backend_dsn or dsn_from_env("BACKEND_DB_"), args.out)
    # Coverage is judged against one interval per table, so the setting takes the
    # coarsest interval of the period: a finer one would call the coarser months
    # incomplete. Tables coarser than daily cannot be judged on a daily window.
    cadences = {t: v["profile"].get("coarsest_interval_seconds") for t, v in manifest["tables"].items()}
    changing = {t: v["profile"]["interval_by_month"] for t, v in manifest["tables"].items()
                if len(set((v["profile"].get("interval_by_month") or {}).values())) > 1}
    manifest["cadence_settings"] = {
        "EXPECTED_STEP_SECONDS_BY_TABLE": ",".join(f"{t}={s}" for t, s in sorted(cadences.items()) if s and s != 3600 and s < 86400),
        "coarser_than_daily": sorted(t for t, s in cadences.items() if s and s >= 86400),
        "interval_changes_within_period": changing}
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "MANIFEST.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    with open(os.path.join(args.out, "README.md"), "w") as f:
        f.write(readme(manifest))
    print(json.dumps(manifest["cadence_settings"], indent=2))
    print(f"wrote {args.out}/MANIFEST.json ({len(manifest['tables'])} tables)")


def export_notifications(backend_dsn: str, out: str) -> Dict[str, Any]:
    """The simulation notifications of an application database, the seed of the
    notification tasks, as backend/simulation_notifications.csv.gz."""
    bcon = connect(backend_dsn)
    cols = columns(bcon, NOTIFICATIONS_TABLE)
    q = sql.SQL("SELECT * FROM {t} ORDER BY {o}").format(t=sql.Identifier(NOTIFICATIONS_TABLE),
                                                            o=sql.SQL(", ").join(sql.Identifier(c) for c in cols))
    data = export_bytes(bcon, "COPY (" + q.as_string(bcon) + ") TO STDOUT WITH (FORMAT csv, HEADER true)")
    rel = "backend/simulation_notifications.csv.gz"
    write_gz(os.path.join(out, rel), data)
    entry = {"table": NOTIFICATIONS_TABLE, "path": rel, "rows": max(0, data.count(b"\n") - 1), "sha256": sha256(data),
             "source": describe(backend_dsn)}
    print(f"{'notifications':42s} rows {entry['rows']:8d}")
    if not entry["rows"]:
        print("warning: the application database has no simulation notifications; the notification tasks need some")
    return entry


def cmd_notifications(args) -> None:
    """Add the notifications to an existing snapshot, for when the measurement
    database and the application database are on different machines."""
    m = load_manifest(args.snapshot)
    m["notifications"] = export_notifications(args.backend_dsn or dsn_from_env("BACKEND_DB_"), args.snapshot)
    with open(os.path.join(args.snapshot, "MANIFEST.json"), "w") as f:
        json.dump(m, f, indent=2)
    with open(os.path.join(args.snapshot, "README.md"), "w") as f:
        f.write(readme(m))
    print(f"updated {args.snapshot}/MANIFEST.json")


def readme(m: Dict[str, Any]) -> str:
    lines = ["# Measurement snapshot", "",
             f"Period {m['period'][0]} to {m['period'][1]}, timestamps in UTC. One gzipped CSV per table and month",
             "(`measurements/<table>/<YYYY-MM>.csv.gz`); `MANIFEST.json` lists every file with its row count and the",
             "SHA-256 of its content, and every table with its sampling interval, gaps and null counts.",
             "Load and verify with `scripts/snapshot.py load` (see `data/README.md`).", "",
             "| Table | Source | Rows | Interval (s) | Licence note |", "|---|---|---|---|---|"]
    for t, v in sorted(m["tables"].items()):
        lines.append(f"| {t} | {v['source']} | {v['rows']} | {v['profile'].get('interval_seconds', '')} | {v['licence_note']} |")
    if m.get("notifications"):
        lines += ["", f"`backend/simulation_notifications.csv.gz`: {m['notifications']['rows']} simulation notifications "
                  "of the application database, the seed of the notification tasks."]
    held = {t: v["withheld"] for t, v in sorted(m["tables"].items()) if v.get("withheld")}
    if held:
        lines += ["", "The files of the following tables are not distributed, because their publishers distribute",
                  "them under their own terms. `MANIFEST.json` keeps their row counts and checksums; obtain them from",
                  "the source and load them into the evaluation database to run the tasks that read them.", ""]
        lines += [f"- {t}: {why}." for t, why in held.items()]
    lines += ["", "Sources: the ENTSO-E Transparency Platform (https://transparency.entsoe.eu) and the Greek",
              "transmission system operator IPTO (https://www.admie.gr), under their terms of use.",
              "Weather data by Open-Meteo.com (https://open-meteo.com), CC BY 4.0.", ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# Load, verify, seed
# ----------------------------------------------------------------------------
def load_manifest(snapshot: str) -> Dict[str, Any]:
    with open(os.path.join(snapshot, "MANIFEST.json")) as f:
        return json.load(f)


def checked(snapshot: str, entry: Dict[str, Any]) -> bytes:
    data = read_gz(os.path.join(snapshot, entry["path"]))
    if sha256(data) != entry["sha256"]:
        raise SystemExit(f"checksum mismatch: {entry['path']} differs from the manifest")
    return data


def copy_in(con, table: str, data: bytes) -> None:
    header = next(csv.reader(io.StringIO(data.split(b"\n", 1)[0].decode())))
    have = set(columns(con, table))
    for c in header:
        if c not in have:
            # The ingestion adds generation columns as the source reports new
            # production types; a measurement column is numeric.
            with con.cursor() as cur:
                cur.execute(sql.SQL("ALTER TABLE {t} ADD COLUMN {c} NUMERIC").format(t=sql.Identifier(table), c=sql.Identifier(c)))
            have.add(c)
            print(f"added column {table}.{c} NUMERIC (in the snapshot, not in data/schema.sql)")
    q = sql.SQL("COPY {t} ({c}) FROM STDIN WITH (FORMAT csv, HEADER true)").format(
        t=sql.Identifier(table), c=sql.SQL(", ").join(sql.Identifier(h) for h in header))
    with con.cursor() as cur:
        cur.copy_expert(q.as_string(con), io.BytesIO(data))


def create_database(dsn: str) -> None:
    params = dict(p.split("=", 1) for p in dsn.split() if "=" in p)
    name = params.get("dbname")
    admin = " ".join(f"{k}={v}" for k, v in {**params, "dbname": "postgres"}.items())
    con = psycopg2.connect(admin)
    con.autocommit = True
    with con.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
        if not cur.fetchone():
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            print(f"created database {name}")
    con.close()


def cmd_load(args) -> None:
    dsn = args.target_dsn or dsn_from_env("DB_")
    m = load_manifest(args.snapshot)
    if args.create_db:
        create_database(dsn)
    con = connect(dsn)
    with con.cursor() as cur, open(SCHEMA) as f:
        cur.execute(f.read())
    con.commit()
    for table, v in sorted(m["tables"].items()):
        if args.tables and table not in args.tables:
            continue
        if not files_present(args.snapshot, v):
            print(f"skipped {table:41s} its files are not in this snapshot ({v.get('withheld') or 'withheld'})")
            continue
        n = 0
        for entry in v["files"]:
            data = checked(args.snapshot, entry)
            with con.cursor() as cur:
                cur.execute(sql.SQL("DELETE FROM {t} WHERE timestamp >= %s AND timestamp < %s").format(t=sql.Identifier(table)),
                            (entry["from"], entry["to"]))
            copy_in(con, table, data)
            n += entry["rows"]
        con.commit()
        print(f"loaded {table:42s} {n:8d} rows")
    ok = verify(con, args.snapshot, m, args.tables)
    raise SystemExit(0 if ok else 1)


def same_values(a: bytes, b: bytes) -> bool:
    """The same header, rows and values, numbers compared as exact decimals
    (a source column of another numeric type can print 1e-05 where NUMERIC
    prints 0.00001)."""
    from decimal import Decimal, InvalidOperation
    ra = list(csv.reader(io.StringIO(a.decode())))
    rb = list(csv.reader(io.StringIO(b.decode())))
    if len(ra) != len(rb) or not ra or ra[0] != rb[0]:
        return False
    for x, y in zip(ra[1:], rb[1:]):
        if len(x) != len(y):
            return False
        for u, w in zip(x, y):
            if u == w:
                continue
            try:
                if Decimal(u) != Decimal(w):
                    return False
            except InvalidOperation:
                return False
    return True


def verify(con, snapshot: str, m: Dict[str, Any], only: Optional[List[str]] = None) -> bool:
    """Re-export every snapshot file from the database, with the file's own
    columns in the file's order (a table created from schema.sql can order its
    columns differently from the source), and compare it with the file."""
    bad = formatting = 0
    for table, v in sorted(m["tables"].items()):
        if only and table not in only:
            continue
        if not files_present(snapshot, v):
            print(f"not verified: {table}, its files are not in this snapshot")
            continue
        for entry in v["files"]:
            original = checked(snapshot, entry)
            header = next(csv.reader(io.StringIO(original.split(b"\n", 1)[0].decode())))
            data = export_bytes(con, copy_query(con, table, datetime.fromisoformat(entry["from"]),
                                                datetime.fromisoformat(entry["to"]), cols=header))
            if sha256(data) == entry["sha256"]:
                continue
            if same_values(original, data):
                formatting += 1
                continue
            bad += 1
            print(f"MISMATCH {entry['path']}: the database content differs from the snapshot file")
    if bad:
        print(f"{bad} file(s) differ")
    elif formatting:
        print(f"verified: the database holds the snapshot's values ({formatting} file(s) differ in number formatting only)")
    else:
        print("verified: the database holds exactly the snapshot files")
    return not bad


def cmd_withhold(args) -> None:
    """Prepare a snapshot for publication: remove the files of the WITHHELD
    tables, keep their manifest entries, and rewrite the licence notes and the
    README."""
    m = load_manifest(args.snapshot)
    removed = 0
    for table, v in m["tables"].items():
        v["source"], v["licence_note"] = source_of(table)
        if table not in WITHHELD:
            continue
        v["withheld"] = WITHHELD[table]
        for e in v["files"]:
            path = os.path.join(args.snapshot, e["path"])
            if os.path.exists(path):
                os.remove(path)
                removed += 1
        folder = os.path.join(args.snapshot, "measurements", table)
        if os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
    with open(os.path.join(args.snapshot, "MANIFEST.json"), "w") as f:
        json.dump(m, f, indent=2)
    with open(os.path.join(args.snapshot, "README.md"), "w") as f:
        f.write(readme(m))
    print(f"withheld {', '.join(sorted(WITHHELD))}: {removed} file(s) removed; manifest and README rewritten")


def cmd_verify(args) -> None:
    con = connect(args.target_dsn or dsn_from_env("DB_"))
    raise SystemExit(0 if verify(con, args.snapshot, load_manifest(args.snapshot), args.tables) else 1)


def cmd_seed_backend(args) -> None:
    if not args.confirm_evaluation_instance:
        raise SystemExit("seed-backend deletes every simulation notification of the target application database; "
                         "run it on the evaluation instance only, with --confirm-evaluation-instance")
    m = load_manifest(args.snapshot)
    if not m.get("notifications"):
        raise SystemExit("the snapshot has no notifications (export with --notifications)")
    data = checked(args.snapshot, m["notifications"])
    con = connect(args.backend_dsn or dsn_from_env("BACKEND_DB_"))
    with con.cursor() as cur:
        cur.execute(sql.SQL("TRUNCATE {t} RESTART IDENTITY").format(t=sql.Identifier(NOTIFICATIONS_TABLE)))
    copy_in(con, NOTIFICATIONS_TABLE, data)
    with con.cursor() as cur:
        cur.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s, 'id'), COALESCE((SELECT max(id) FROM {t}), 1))")
                    .format(t=sql.Identifier(NOTIFICATIONS_TABLE)), (NOTIFICATIONS_TABLE,))
        cur.execute(sql.SQL("SELECT count(*) FROM {t}").format(t=sql.Identifier(NOTIFICATIONS_TABLE)))
        n = cur.fetchone()[0]
    con.commit()
    print(f"seeded {n} notifications (snapshot: {m['notifications']['rows']})")


# ----------------------------------------------------------------------------
# Suite check: does the snapshot hold every input the suite reads?
# ----------------------------------------------------------------------------
MAPPED_CATEGORIES = ("fossil_brown_coal_lignite", "fossil_gas", "fossil_oil", "hydro_pumped_storage",
                     "hydro_water_reservoir", "solar", "wind_onshore")


def _read_table(snapshot: str, m: Dict[str, Any], table: str) -> Dict[datetime, Dict[str, Optional[float]]]:
    rows: Dict[datetime, Dict[str, Optional[float]]] = {}
    for entry in (m["tables"].get(table) or {}).get("files", []):
        data = checked(snapshot, entry).decode()
        for r in csv.DictReader(io.StringIO(data)):
            t = datetime.fromisoformat(r.pop("timestamp"))
            rows[t] = {k: (float(v) if v not in ("", None) else None) for k, v in r.items()}
    return rows


def _window(rows, a: datetime, b: datetime, field: str) -> Tuple[int, int, float]:
    """(samples present, samples with a value of field, median spacing) in [a, b)."""
    ts = sorted(t for t in rows if a <= t < b)
    vals = sum(1 for t in ts if rows[t].get(field) is not None)
    d = [(y - x).total_seconds() for x, y in zip(ts, ts[1:])]
    return len(ts), vals, (statistics.median(d) if d else 3600.0)


def cmd_check_suite(args) -> None:
    """Every input the suite reads, checked against the snapshot files: the
    series and UTC day of each retrieval (absent for the no-data tasks), the
    load and the mapped generation categories of each simulated hour, the
    notifications the notification tasks ask for, and the inputs of the
    forecasting jobs on the job day. Reads the files only; no database."""
    m = load_manifest(args.snapshot)
    tables: Dict[str, Dict[datetime, Dict[str, Optional[float]]]] = {}

    def table(name):
        if name not in tables:
            tables[name] = _read_table(args.snapshot, m, name)
        return tables[name]
    cadence = dict(p.split("=", 1) for p in (args.cadences or "").split(",") if "=" in p)
    issues, checked_n = [], 0
    with open(args.suite) as f:
        suite = [json.loads(line) for line in f if line.strip()]
    for t in suite:
        exp = t.get("expected") or {}
        if t["category"] in ("malformed_request", "backend_failure") or (t.get("fixture") or {}).get("tool_failure"):
            continue
        calls = exp.get("calls") or ([{"tool": exp.get("primary_tool") or (exp.get("tool_sequence") or [None])[-1],
                                       "args": exp.get("args") or {}}])
        for c in calls:
            tool, a = c.get("tool"), c.get("args") or {}
            if tool == "data_retrieval" and a.get("table") in m["tables"]:
                checked_n += 1
                d0 = datetime.fromisoformat(str(a["start_date"])[:10])
                d1 = datetime.fromisoformat(str(a.get("end_date") or a["start_date"])[:10]) + timedelta(days=1)
                n, v, spacing = _window(table(a["table"]), d0, d1, a.get("variable"))
                if t["category"] == "no_data" or exp.get("expect_final_type") == "no_data":
                    if n:
                        issues.append((t["id"], f"{a['table']} has {n} rows on {a['start_date']}, the task expects none"))
                    continue
                step = float(cadence.get(a["table"], args.step_seconds))
                expected = (d1 - d0).total_seconds() / step
                if v == 0:
                    issues.append((t["id"], f"no {a.get('variable')} in {a['table']} on {a['start_date']}"))
                elif v / expected < args.threshold:
                    issues.append((t["id"], f"{a['table']}.{a.get('variable')} coverage {v}/{expected:.0f} on {a['start_date']}, "
                                            "below the threshold: the answer becomes the incomplete-data diagnostic"))
                elif v < n or v / expected < 1.0:
                    issues.append((t["id"], f"warning: {a['table']}.{a.get('variable')} {v} values of {n} rows on {a['start_date']}"))
            elif tool in ("simulate_scenario_hour", "simulate_with_line_outages") and a.get("datetime"):
                checked_n += 1
                h0 = datetime.fromisoformat(str(a["datetime"]).replace("T", " ")[:19])
                h1 = h0 + timedelta(hours=1)
                _, lv, _ = _window(table("total_load_actual"), h0, h1, "actual_load")
                gen = [r for tt, r in table("actual_generation_per_type").items() if h0 <= tt < h1]
                if not lv:
                    issues.append((t["id"], f"no total_load_actual in the hour {h0}"))
                if not gen:
                    issues.append((t["id"], f"no actual_generation_per_type in the hour {h0}"))
                else:
                    miss = [k for k in MAPPED_CATEGORIES if all(r.get(k) is None for r in gen)]
                    if miss:
                        issues.append((t["id"], f"operating point of {h0} incomplete: no {', '.join(miss)}"))
            elif tool in ("get_notifications", "fetch_notification_details"):
                checked_n += 1
                notif = m.get("notifications")
                if not notif or not notif.get("rows"):
                    issues.append((t["id"], "no notifications in the snapshot (add them with the notifications step)"))
                elif tool == "get_notifications" and a.get("count") and notif["rows"] < int(a["count"]):
                    issues.append((t["id"], f"asks for {a['count']} notifications, the snapshot has {notif['rows']}"))
                elif tool == "fetch_notification_details" and a.get("notification_id") is not None:
                    ids = {int(r["id"]) for r in csv.DictReader(io.StringIO(checked(args.snapshot, notif).decode()))}
                    if int(a["notification_id"]) not in ids:
                        issues.append((t["id"], f"notification {a['notification_id']} is not in the snapshot"))
    # Forecasting jobs executed by the approved approval tasks
    if args.job_day:
        day = datetime.fromisoformat(args.job_day)
        for name, field, a, b in (("openmeteo", "temperature_2m_avg", day - timedelta(days=1), day),
                                  ("total_load_actual", "actual_load", day - timedelta(days=1), day),
                                  ("total_load_day_ahead", "total_load", day, day + timedelta(days=1)),
                                  ("generation_forecast_day_ahead", "scheduled_generation", day, day + timedelta(days=1))):
            rows = table(name)
            hours = {tt.replace(minute=0, second=0) for tt, r in rows.items() if a <= tt < b and r.get(field) is not None}
            checked_n += 1
            if len(hours) < 24:
                issues.append(("job day " + args.job_day, f"{name}.{field} has values in {len(hours)} of 24 hours of {a.date()}"))
    for tid, msg in issues:
        print(f"{tid:52s} {msg}")
    errors = [i for i in issues if not i[1].startswith("warning")]
    print(f"checked {checked_n} inputs of {len(suite)} tasks: {len(errors)} problem(s), {len(issues) - len(errors)} warning(s)")
    raise SystemExit(1 if errors else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export")
    e.add_argument("--start", required=True, help="first day, YYYY-MM-DD")
    e.add_argument("--end", required=True, help="last day, YYYY-MM-DD (inclusive)")
    e.add_argument("--out", default="data/snapshot")
    e.add_argument("--tables", nargs="*", default=None, help="default: the tables the evaluation reads (EVALUATION_TABLES)")
    e.add_argument("--all-tables", action="store_true", help="every measurement table of data/schema.sql")
    e.add_argument("--exclude-tables", nargs="*", default=[])
    e.add_argument("--notifications", action="store_true", help="also export the simulation notifications")
    e.add_argument("--source-dsn", default=None)
    e.add_argument("--backend-dsn", default=None)
    lo = sub.add_parser("load")
    lo.add_argument("--snapshot", default="data/snapshot")
    lo.add_argument("--target-dsn", default=None)
    lo.add_argument("--create-db", action="store_true")
    lo.add_argument("--tables", nargs="*", default=None)
    v = sub.add_parser("verify")
    v.add_argument("--snapshot", default="data/snapshot")
    v.add_argument("--target-dsn", default=None)
    v.add_argument("--tables", nargs="*", default=None)
    cs = sub.add_parser("check-suite")
    cs.add_argument("--snapshot", default="data/snapshot")
    cs.add_argument("--suite", default="benchmark/tasks_v3.jsonl")
    cs.add_argument("--job-day", default=None, help="FORECAST_JOB_DAY of the campaign")
    cs.add_argument("--step-seconds", type=float, default=3600.0, help="EXPECTED_STEP_SECONDS")
    cs.add_argument("--cadences", default="", help="EXPECTED_STEP_SECONDS_BY_TABLE")
    cs.add_argument("--threshold", type=float, default=0.5, help="INCOMPLETE_COVERAGE_THRESHOLD")
    nt = sub.add_parser("notifications")
    nt.add_argument("--snapshot", default="data/snapshot")
    nt.add_argument("--backend-dsn", default=None)
    w = sub.add_parser("withhold", help="remove the files of tables that their publishers distribute, before publishing")
    w.add_argument("--snapshot", default="data/snapshot")
    s = sub.add_parser("seed-backend")
    s.add_argument("--snapshot", default="data/snapshot")
    s.add_argument("--backend-dsn", default=None)
    s.add_argument("--confirm-evaluation-instance", action="store_true")
    args = ap.parse_args()
    {"export": cmd_export, "load": cmd_load, "verify": cmd_verify, "notifications": cmd_notifications,
     "check-suite": cmd_check_suite, "seed-backend": cmd_seed_backend, "withhold": cmd_withhold}[args.command](args)


if __name__ == "__main__":
    main()
