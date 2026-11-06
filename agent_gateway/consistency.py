"""Deterministic request-to-call consistency check of the governance layer.

The schema check establishes that a proposed call is well formed. This check
compares the call with what the operator's request states explicitly, so that a
well-formed call to the wrong source, day, hour, count or set of lines is
detected before dispatch instead of producing a grounded but wrong read.

Only explicit statements are used: ISO dates and date-times, a count written in
digits next to "most recent", "latest", "newest" or "last", the line indices
after "line" or "lines", and the sources named by the controlled vocabulary
below. A request that states none of them is not checked, and an argument whose
value is outside the vocabulary (an unknown table, for example) is left to the
schema and backend checks. Multi-source requests pass when the call matches one
of the named sources. The module has no Django dependency, so the gateway, the
baselines and the offline replay (evaluation/consistency_replay.py) apply the
same rules.

Modes (REQUEST_CHECK_MODE): off, flag (dispatch and report the mismatch in the
answer and the audit record), enforce (reject the call before dispatch with the
mismatch as the reason, which the model sees and may correct within the step
budget), clarify (end the turn with a deterministic clarification question).
"""

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

REQUEST_CHECK_VERSION = "1.0"
MODES = ("off", "flag", "enforce", "clarify")

# Controlled vocabulary: request phrase -> (table, variable or None). Matched
# case-insensitively, longest phrase first, without overlap, so that "day-ahead
# total load" never also counts as a mention of another source. Literal table
# names are included so that a request naming the table directly is covered.
SOURCE_TERMS: List[Tuple[str, str, Optional[str]]] = [
    ("day-ahead total load", "total_load_day_ahead", "total_load"),
    ("day ahead total load", "total_load_day_ahead", "total_load"),
    ("day-ahead load", "total_load_day_ahead", "total_load"),
    ("day ahead load", "total_load_day_ahead", "total_load"),
    ("load forecast", "total_load_day_ahead", "total_load"),
    ("actual total load", "total_load_actual", "actual_load"),
    ("actual load", "total_load_actual", "actual_load"),
    ("measured load", "total_load_actual", "actual_load"),
    ("realized load", "total_load_actual", "actual_load"),
    ("day-ahead prices", "day_ahead_prices", "price"),
    ("day ahead prices", "day_ahead_prices", "price"),
    ("day-ahead price", "day_ahead_prices", "price"),
    ("day ahead price", "day_ahead_prices", "price"),
    ("market price", "day_ahead_prices", "price"),
    ("prices", "day_ahead_prices", "price"),
    ("price", "day_ahead_prices", "price"),
    ("scheduled generation", "generation_forecast_day_ahead", "scheduled_generation"),
    ("generation forecast", "generation_forecast_day_ahead", "scheduled_generation"),
    ("ipto day-ahead renewable forecast", "ipto_1day_ahead_res_forecast", "res_forecast"),
    ("day-ahead renewable forecast", "ipto_1day_ahead_res_forecast", "res_forecast"),
    ("day ahead renewable forecast", "ipto_1day_ahead_res_forecast", "res_forecast"),
    ("renewable forecast", "ipto_1day_ahead_res_forecast", "res_forecast"),
    ("renewable generation", "ipto_1day_ahead_res_forecast", "res_forecast"),
    ("res forecast", "ipto_1day_ahead_res_forecast", "res_forecast"),
    ("hydro reservoir storage", "hydro_reservoir_storage", "stored_energy"),
    ("hydro reservoir", "hydro_reservoir_storage", "stored_energy"),
    ("reservoir storage", "hydro_reservoir_storage", "stored_energy"),
    ("stored energy", "hydro_reservoir_storage", "stored_energy"),
    ("wind and solar forecast", "generation_forecast_windsolar", None),
    ("wind and solar", "generation_forecast_windsolar", None),
    ("wind generation", "generation_forecast_windsolar", "wind_dayahead"),
    ("wind forecast", "generation_forecast_windsolar", "wind_dayahead"),
    ("solar generation", "generation_forecast_windsolar", "solar_dayahead"),
    ("solar forecast", "generation_forecast_windsolar", "solar_dayahead"),
    ("wind", "generation_forecast_windsolar", "wind_dayahead"),
    ("solar", "generation_forecast_windsolar", "solar_dayahead"),
]
KNOWN_TABLES = sorted({t for _, t, _ in SOURCE_TERMS})
SOURCE_TERMS = SOURCE_TERMS + [(t, t, None) for t in KNOWN_TABLES]

_DATETIME_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})[T ](\d{1,2}):(\d{2})(?::(\d{2}))?\b")
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_COUNT_RE = re.compile(r"\b(?:(\d{1,3})\s+(?:most\s+recent|latest|newest|last|recent)|(?:most\s+recent|latest|newest|last|top)\s+(\d{1,3}))\b",
                       re.IGNORECASE)
_LINES_RE = re.compile(r"\blines?\s+((?:\d+\s*(?:,|and|&)?\s*)+)", re.IGNORECASE)


def _valid_date(text: str) -> Optional[str]:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def extract(request_text: str) -> Dict[str, Any]:
    """The explicit statements of a request: dates, date-times, a record count,
    line indices and the named sources."""
    text = request_text or ""
    low = text.lower()
    out: Dict[str, Any] = {"dates": [], "datetimes": [], "count": None, "lines": None, "sources": []}
    for m in _DATETIME_RE.finditer(text):
        d = _valid_date(m.group(1))
        hh, mm, ss = int(m.group(2)), int(m.group(3)), int(m.group(4) or 0)
        if d and hh < 24 and mm < 60 and ss < 60:
            out["datetimes"].append(f"{d} {hh:02d}:{mm:02d}:{ss:02d}")
    for m in _DATE_RE.finditer(text):
        d = _valid_date(m.group(1))
        if d and d not in out["dates"]:
            out["dates"].append(d)
    m = _COUNT_RE.search(text)
    if m:
        out["count"] = int(m.group(1) or m.group(2))
    m = _LINES_RE.search(text)
    if m:
        out["lines"] = sorted({int(x) for x in re.findall(r"\d+", m.group(1))})
    taken = [False] * len(low)
    for phrase, table, variable in sorted(SOURCE_TERMS, key=lambda x: -len(x[0])):
        for m in re.finditer(r"(?<![a-z0-9_])" + re.escape(phrase) + r"(?![a-z0-9_])", low):
            if any(taken[m.start():m.end()]):
                continue
            for i in range(m.start(), m.end()):
                taken[i] = True
            if (table, variable) not in out["sources"]:
                out["sources"].append((table, variable))
    # A table-level mention adds nothing when a variable-level mention of the
    # same table exists ("wind and solar forecast" together with "wind generation").
    with_var = {t for t, v in out["sources"] if v}
    out["sources"] = [(t, v) for t, v in out["sources"] if v or t not in with_var]
    return out


def _norm_dt(value: Any) -> Optional[str]:
    m = _DATETIME_RE.search(str(value or ""))
    if not m:
        return None
    d = _valid_date(m.group(1))
    if not d:
        return None
    return f"{d} {int(m.group(2)):02d}:{int(m.group(3)):02d}:{int(m.group(4) or 0):02d}"


def check_call(request_text: str, tool: str, args: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Mismatches between a validated call and the request's explicit statements.
    Each mismatch names the argument, the value the call carries and the values
    the request states. An empty list means consistent or not checkable."""
    st = extract(request_text)
    args = args or {}
    found: List[Dict[str, Any]] = []
    if tool == "data_retrieval":
        table, variable = str(args.get("table") or ""), str(args.get("variable") or "")
        if st["sources"] and table in KNOWN_TABLES:
            ok = any(table == t and (v is None or variable == v) for t, v in st["sources"])
            if not ok:
                found.append({"argument": "source", "call": f"{table}.{variable}",
                              "request": [f"{t}.{v}" if v else t for t, v in st["sources"]]})
        stated = sorted(set(st["dates"]) | {d[:10] for d in st["datetimes"]})
        if stated:
            for key in ("start_date", "end_date"):
                if args.get(key) and str(args.get(key))[:10] not in stated:
                    found.append({"argument": key, "call": str(args.get(key))[:10], "request": stated})
    elif tool in ("simulate_scenario_hour", "simulate_with_line_outages"):
        call_dt = _norm_dt(args.get("datetime"))
        if st["datetimes"] and call_dt and call_dt not in st["datetimes"]:
            found.append({"argument": "datetime", "call": call_dt, "request": st["datetimes"]})
        elif not st["datetimes"] and st["dates"] and call_dt and call_dt[:10] not in st["dates"]:
            found.append({"argument": "datetime", "call": call_dt, "request": st["dates"]})
        if tool == "simulate_with_line_outages" and st["lines"] is not None:
            call_lines = sorted({int(x) for x in (args.get("out_of_service_lines") or []) if str(x).lstrip("-").isdigit()})
            if call_lines != st["lines"]:
                found.append({"argument": "out_of_service_lines", "call": call_lines, "request": st["lines"]})
    elif tool == "get_notifications":
        if st["count"] is not None and args.get("count") != st["count"]:
            found.append({"argument": "count", "call": args.get("count"), "request": [st["count"]]})
    return found


def describe(mismatches: List[Dict[str, Any]]) -> str:
    """One sentence per mismatch, for the model (enforce), the operator (flag,
    clarify) and the audit record."""
    parts = []
    for m in mismatches:
        req = m.get("request")
        req_txt = ", ".join(str(x) for x in req) if isinstance(req, list) else str(req)
        if m.get("call") is None:
            parts.append(f"the call does not set {m['argument']} while the request states {req_txt}")
        else:
            parts.append(f"the call uses {m['argument']}={m.get('call')} while the request states {req_txt}")
    return "; ".join(parts)
