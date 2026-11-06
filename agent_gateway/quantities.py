"""Quantity semantics shared by the governance layer and the offline scorer.

This module has no Django dependency. It defines, in one place and one
version, what counts as a quantitative claim in text, how a displayed value is
matched against a source value, how values are formatted by the renderer,
which typed facts a deterministic summary yields, and how a delivered text's
claims bind to facts. The runtime output boundary (agent_gateway/views.py),
the evidence collector and the evaluator (evaluation/score.py) import it, so
they cannot drift apart.

Documented policies of the answer contract (applied to every configuration):
- A claim is one clause: a fact label, the nearest number, the token attached
  to that number as unit, the instants of the same clause as time, and its
  polarity. Clauses split at ';' and at coordinating 'and'/'while'/'whereas'
  between claims. A claim without an instant takes the single instant of an
  immediately following bare sentence ("It occurred at ...").
- A negated clause ("not", "never", "no longer", "isn't", "wasn't") is not an
  assertion of the value.
- Units compare case-sensitively through an explicit alias table; a claim
  that states no unit is accepted (the value and label are checked), which
  is a documented leniency, not an accident.
- A statistic word alone ("the peak") refers to a fact only when exactly one
  fact of that statistic exists in the reference pool.
- Instants are compared to the second; fractional seconds are not preserved.
- Records are matched one to one: distinct identifiers first, then at most one
  record per distinct time mentioned that no identified record already carries.
"""

import json
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

QUANTITY_SEMANTICS_VERSION = "1.6"

# Numbers in any notation, optionally fused to a unit or percent sign; the
# numeric part is captured. Letter-led tokens (p95, R2, L12) are excluded by the
# look-behind, short upper-case element ids with a hyphen (N-1, L-12) are
# removed first; lower-case unit prefixes (kV-220) are not identifiers.
NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])(-?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)(?:\s?(?:%|[A-Za-zµ]{1,6}))?(?![A-Za-z0-9_])")
DATETIME_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
REF_RE = re.compile(r"\[(F\d+|P\d+)\]")
ELEMENT_ID_RE = re.compile(r"\b[A-Z]{1,2}-\d{1,3}\b")
_WORDS = (r"(?:zero|no|none|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|"
          r"fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|half|a dozen|dozens)")
_NOUNS = (r"(?:percent|per cent|MW|MWh|GW|GWh|kV|MVA|Hz|pu|p\.u\.|buses|lines|hours|samples|violations|overloads|"
          r"notifications|records|tables|megawatts?|kilovolts?|gigawatts?|megawatt-hours?)")
WORD_QUANTITY_RE = re.compile(rf"\b({_WORDS}(?:\s+(?:hundred|thousand|million|billion))?)\s+{_NOUNS}\b", re.IGNORECASE)


ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")

STATISTIC_WORDS = {
    "maximum": ("maximum", "max", "peak", "highest", "largest", "top"),
    "minimum": ("minimum", "min", "lowest", "smallest", "bottom"),
    "mean": ("mean", "average", "avg"),
    "p10": ("p10", "10th percentile"), "p50": ("p50", "median", "50th percentile"),
    "p90": ("p90", "90th percentile"), "p95": ("p95", "95th percentile"),
}


def normalize_digits(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    return "".join(str(unicodedata.digit(ch)) if (ch.isdigit() and not ch.isascii()) else ch for ch in t)


def numeric_tokens(text: str) -> List[str]:
    """Literal quantity claims of a text: numbers in any notation (decimal,
    leading-decimal, scientific, unit-fused, percent) and number words next to
    a unit or magnitude noun. Dates, clock times, typed references and short
    element identifiers are not claims."""
    t = normalize_digits(text)
    t = REF_RE.sub(" ", t)
    t = DATETIME_RE.sub(" ", t)
    t = TIME_RE.sub(" ", t)
    t = ELEMENT_ID_RE.sub(" ", t)
    out = [m.group(1) for m in NUM_RE.finditer(t)]
    out += [m.group(1) for m in WORD_QUANTITY_RE.finditer(t)]
    return out


def temporal_tokens(text: str) -> List[str]:
    """Literal dates, datetimes and clock times of a text, references removed."""
    t = REF_RE.sub(" ", normalize_digits(text))
    return DATETIME_RE.findall(t) + TIME_RE.findall(DATETIME_RE.sub(" ", t))


def numbers_in(obj: Any) -> List[float]:
    """All numeric values inside a JSON-like object, including numbers inside strings."""
    out: List[float] = []

    def walk(x):
        if isinstance(x, bool):
            return
        if isinstance(x, (int, float)):
            if x == x and x not in (float("inf"), float("-inf")):
                out.append(float(x))
        elif isinstance(x, str):
            for tk in numeric_tokens(x):
                try:
                    out.append(float(tk))
                except ValueError:
                    pass
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
    walk(obj)
    return out


_WORD_VALUES = {"zero": 0.0, "no": 0.0, "none": 0.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0,
                "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0, "eleven": 11.0, "twelve": 12.0,
                "fifteen": 15.0, "twenty": 20.0, "thirty": 30.0, "forty": 40.0, "fifty": 50.0, "sixty": 60.0,
                "seventy": 70.0, "eighty": 80.0, "ninety": 90.0, "hundred": 100.0, "thousand": 1e3, "million": 1e6,
                "billion": 1e9, "half": 0.5, "a dozen": 12.0, "dozens": 24.0}


def token_value(token: str) -> Optional[float]:
    """The value of a numeric or number-word token ("one million" -> 1e6), or None."""
    try:
        return float(token)
    except ValueError:
        pass
    words = token.lower().split()
    if not words or any(w not in _WORD_VALUES for w in words) and token.lower() not in _WORD_VALUES:
        return None
    if token.lower() in _WORD_VALUES:
        return _WORD_VALUES[token.lower()]
    total = 1.0
    for w in words:
        total *= _WORD_VALUES[w]
    return total


def is_grounded(token: str, allowed_values: List[float]) -> bool:
    """Rounding policy. Decimal token: some allowed value rounded to the token's
    decimals equals it. Scientific token: some allowed value formatted at the
    token's significant digits prints the same mantissa and exponent. A
    number-word token carries its value and is matched exactly."""
    tv = token_value(token)
    if tv is None:
        return False
    try:
        float(token)
    except ValueError:
        return any(v == tv for v in allowed_values)
    if "e" in token.lower():
        mant = token.lower().split("e")[0].lstrip("-")
        sig = len(mant.replace(".", "").lstrip("0")) or 1
        return any(f"{v:.{sig - 1}e}" == f"{tv:.{sig - 1}e}" for v in allowed_values)
    d = len(token.split(".")[1]) if "." in token else 0
    return any(round(v, d) == tv for v in allowed_values)


def unsupported_tokens(text: str, allowed_values: List[float]) -> List[str]:
    """Quantity tokens of a text, numeric or number words, that no allowed value supports."""
    return [tk for tk in numeric_tokens(text) if not is_grounded(tk, allowed_values)]


def fmt_value(v: Any) -> str:
    """The renderer's formatting policy: integers as integers, decimals rounded
    to three places, small magnitudes in scientific notation with four
    significant digits."""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return "invalid"
        if v.is_integer():
            return str(int(v))
        return f"{round(v, 3):g}" if abs(v) >= 1e-3 else f"{v:.3e}"
    return str(v)


def quality_flags(summary: Any) -> List[str]:
    flags: List[str] = []
    if not isinstance(summary, dict):
        return flags
    if int(summary.get("invalid_values") or 0) > 0 or summary.get("corrupted"):
        flags.append(f"invalid_values={int(summary.get('invalid_values') or 0)}")
    if summary.get("plausibility_warning"):
        flags.append(str(summary.get("plausibility_warning")))
    if summary.get("duplicate_timestamps"):
        flags.append(f"duplicate_timestamps={int(summary.get('duplicate_timestamps'))}")
    if summary.get("out_of_window_rows"):
        flags.append(f"out_of_window_rows={int(summary.get('out_of_window_rows'))}")
    mr = summary.get("mapping_report")
    if isinstance(mr, dict) and (mr.get("unmapped_categories") or mr.get("unknown_elements")):
        flags.append("mapping_incomplete")
    if isinstance(mr, dict) and mr.get("missing_measurements"):
        flags.append("missing_measurements=" + ",".join(str(x) for x in mr["missing_measurements"]))
    asm = summary.get("assessment")
    if isinstance(asm, dict):
        if asm.get("converged") is False:
            flags.append("not_converged")
        if asm.get("unavailable"):
            flags.append("assessment_unavailable")
        elif not asm.get("complete"):
            flags.append(f"assessment_incomplete={asm.get('buses_assessed')}/{asm.get('buses_expected')} buses,"
                         f"{asm.get('lines_assessed')}/{asm.get('lines_expected')} lines")
    if summary.get("warning") == "incomplete_timeseries":
        flags.append("incomplete_timeseries")
    ratio = summary.get("completeness_ratio")
    if isinstance(ratio, (int, float)) and ratio < 1.0:
        flags.append(f"completeness_ratio={round(float(ratio), 3)}")
    return flags


def summary_facts(summary: Any, result: Any = None) -> List[Tuple[str, Any, Optional[str], Optional[str]]]:
    """Typed facts (variable, value, unit, time) of a deterministic summary. For
    a raw-payload summary (summarization ablated) the facts are the numeric
    leaves of the complete result object, capped."""
    out: List[Tuple[str, Any, Optional[str], Optional[str]]] = []
    if not isinstance(summary, dict):
        return out
    stype = summary.get("type")
    if stype == "timeseries_1d_summary":
        vkey = summary.get("value_key") or "value"
        unit = summary.get("unit") or canonical_unit(None, summary.get("y_axis_label"))
        mn, mx = summary.get("min") or {}, summary.get("max") or {}
        if mn.get("value") is not None:
            out.append((f"minimum {vkey}", mn.get("value"), unit, mn.get("time")))
        if mx.get("value") is not None:
            out.append((f"maximum {vkey}", mx.get("value"), unit, mx.get("time")))
        if summary.get("mean") is not None:
            out.append((f"mean {vkey}", summary.get("mean"), unit, None))
        for pk in ("p10", "p50", "p90", "p95"):
            if summary.get(pk) is not None:
                out.append((f"{pk} {vkey}", summary.get(pk), unit, None))
        ru = summary.get("largest_ramp_up") or {}
        if ru.get("delta") is not None:
            out.append((f"largest ramp-up of {vkey}", ru.get("delta"), unit, f"{ru.get('from')} to {ru.get('to')}"))
        rd = summary.get("largest_ramp_down") or {}
        if rd.get("delta") is not None:
            out.append((f"largest ramp-down of {vkey}", rd.get("delta"), unit, f"{rd.get('from')} to {rd.get('to')}"))
        if summary.get("points") is not None:
            out.append((f"number of samples of {vkey}", summary.get("points"), "samples", None))
    elif stype == "risk_timeseries_summary":
        mp = summary.get("max_p_insecure") or {}
        if summary.get("insecure_count") is not None:
            out.append(("insecure hours", summary.get("insecure_count"), "hours", None))
        if mp.get("value") is not None:
            out.append(("maximum insecurity probability", mp.get("value"), None, mp.get("time")))
        if summary.get("longest_insecure_streak") is not None:
            out.append(("longest insecure streak", summary.get("longest_insecure_streak"), "hours", None))
    elif stype == "powerflow_snapshot_summary":
        v, l = summary.get("voltage") or {}, summary.get("loading") or {}
        asm = summary.get("assessment") or {}
        if asm.get("unavailable"):
            # No assessed element: there is no violation count to state.
            return out
        for lab, src, key in (("voltage violations", v, "violations_count"), ("severe voltage violations", v, "severe_violations_count"),
                              ("line overloads", l, "violations_count"), ("severe line overloads", l, "severe_violations_count")):
            if src.get(key) is not None:
                out.append((lab, src.get(key), "count", None))
        for lab, key in (("assessed buses", "buses_assessed"), ("expected buses", "buses_expected"),
                         ("assessed lines", "lines_assessed"), ("expected lines", "lines_expected")):
            if asm.get(key) is not None:
                out.append((lab, asm.get(key), "count", None))
        wu, wo, wl = v.get("worst_undervoltage") or {}, v.get("worst_overvoltage") or {}, l.get("worst_line") or {}
        if wu.get("vm_pu") is not None:
            out.append((f"lowest voltage magnitude at bus {wu.get('bus')}", wu.get("vm_pu"), "pu", None))
        if wo.get("vm_pu") is not None:
            out.append((f"highest voltage magnitude at bus {wo.get('bus')}", wo.get("vm_pu"), "pu", None))
        if wl.get("loading_percent") is not None:
            out.append((f"loading of line {wl.get('line')}", wl.get("loading_percent"), "%", None))
    elif stype == "network_topology_summary":
        if summary.get("buses") is not None:
            out.append(("number of buses", summary.get("buses"), "count", None))
        if summary.get("lines") is not None:
            out.append(("number of lines", summary.get("lines"), "count", None))
    elif stype == "record_list_summary":
        ent = summary.get("entity") or "records"
        out.append((f"number of {ent}", summary.get("count"), "count", None))
        for i, it in enumerate(summary.get("items") or [], start=1):
            if isinstance(it.get("id"), (int, float)) and not isinstance(it.get("id"), bool):
                out.append((f"{ORDINALS[i - 1] if i <= len(ORDINALS) else 'later'} {ent[:-1] if ent.endswith('s') else ent} id",
                            it.get("id"), None, it.get("time")))
    elif stype == "record_summary":
        for k, v in (summary.get("scalars") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append((str(k), v, None, None))
    elif stype == "catalog_summary":
        out.append(("number of tables", summary.get("tables"), "count", None))
        out.append(("number of variables", summary.get("variables"), "count", None))
    else:
        src = result if (stype == "raw_payload" and result is not None) else summary
        if isinstance(src, str):
            try:
                src = json.loads(src)
            except Exception:
                src = {}

        def walk(x, path):
            if len(out) >= 60 or isinstance(x, bool):
                return
            if isinstance(x, (int, float)):
                out.append((path or "value", x, None, None))
            elif isinstance(x, dict):
                for k, val in x.items():
                    walk(val, f"{path}.{k}" if path else str(k))
            elif isinstance(x, list):
                for i, val in enumerate(x[:40]):
                    walk(val, f"{path}[{i}]")
        walk(src, "")
    return out


def call_time(args: Dict[str, Any]) -> Optional[str]:
    """The instant or window a call refers to, from its validated arguments."""
    args = args or {}
    if args.get("datetime"):
        return str(args.get("datetime"))
    if args.get("start_date"):
        return str(args.get("start_date")) + (f" to {args.get('end_date')}" if args.get("end_date") else "")
    return None


def value_present(value: Any, text: str, allowed_tokens: Optional[List[str]] = None) -> bool:
    """Whether a fact value is communicated by a text: some numeric token of the
    text matches the value under the rounding policy."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value) in (text or "") if value is not None else False
    tokens = allowed_tokens if allowed_tokens is not None else numeric_tokens(text)
    return any(is_grounded(tk, [float(value)]) for tk in tokens)


def time_present(fact_time: Optional[str], text: str) -> bool:
    """Whether a fact's time is communicated: its date, or its clock time, or
    the full instant appears in the text."""
    if not fact_time:
        return False
    ft = str(fact_time)
    if ft in (text or ""):
        return True
    m = re.search(r"(\d{4}-\d{2}-\d{2})[T ](\d{1,2}:\d{2})", ft)
    if not m:
        return ft[:10] in (text or "")
    date, hm = m.group(1), m.group(2)
    return (date in (text or "") and hm in (text or "")) or f"{date}T{hm}" in (text or "") or f"{date} {hm}" in (text or "")


# ----------------------------------------------------------------------------
# Instants, annotations and bound claims (delivered-answer correctness)
# ----------------------------------------------------------------------------
_INSTANT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?)?$")


def parse_instant(text: Any):
    """Parse a date or datetime string to a UTC-naive datetime (dates at 00:00),
    or None. A datetime without offset is taken as UTC."""
    from datetime import datetime, timedelta
    m = _INSTANT_RE.match(str(text or "").strip())
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh, mm, ss = int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0)
    try:
        dt = datetime(y, mo, d, hh, mm, ss)
    except ValueError:
        return None
    tz = m.group(7)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        c = tz[1:].replace(":", "")
        dt = dt - sign * timedelta(hours=int(c[:2]), minutes=int(c[2:] or 0))
    return dt


def same_instant(a: Any, b: Any) -> bool:
    """Two instants are the same when they denote the same UTC moment; a date
    equals a datetime only at midnight of that date."""
    da, db = parse_instant(a), parse_instant(b)
    return da is not None and db is not None and da == db


def strip_annotations(text: str) -> str:
    """The claim-bearing part of a delivered answer: the layer's Source line,
    Data quality line and Commentary header are annotations, not claims. The
    Results block is authoritative rendered content and is kept."""
    t = (text or "").replace("Commentary (model text; values rendered by reference): ", "")
    t = re.sub(r"\n\s*Source: .*", "", t, flags=re.S)
    t = re.sub(r"\n\s*Data quality: [^\n]*", "", t)
    return t


def _sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.;!?])\s+|\n+", text or "")
    return [x.strip() for x in parts if x and x.strip()]


def _clauses(sentence: str) -> List[str]:
    """Claim-bearing clauses of a sentence: split at ';' and at a coordinating
    'and' / 'but' / 'while' / 'whereas' / 'rather than' that is followed by
    another claim; a 'rather than' clause is an excluded alternative and is
    marked as negated."""
    sentence = re.sub(r"\s+rather than\s+", "; not ", sentence)
    return [c.strip() for c in re.split(r";|,?\s+(?:and|but|while|whereas)\s+(?=[^.]*\d)", sentence) if c and c.strip()]


NEGATION_RE = re.compile(r"\b(?:not|never|no longer|isn't|wasn't|aren't|weren't|don't|doesn't|didn't|cannot|can't)\b", re.IGNORECASE)

UNIT_ALIASES = {
    "MW": ("MW", "megawatt", "megawatts"), "MWh": ("MWh", "megawatt-hour", "megawatt-hours"),
    "GW": ("GW", "gigawatt", "gigawatts"), "GWh": ("GWh",), "kV": ("kV", "kilovolt", "kilovolts"),
    "kW": ("kW",), "MVA": ("MVA",), "Hz": ("Hz", "hertz"), "pu": ("pu", "p.u.", "p.u"),
    "%": ("%", "percent", "per cent"), "EUR/MWh": ("EUR/MWh", "€/MWh", "Euros/MWh", "Euro/MWh", "euros/MWh"),
    "hours": ("hours", "hour", "h"), "samples": ("samples", "sample"), "count": ("count",),
    "degC": ("degC", "Celsius", "°C", "celsius"), "m/s": ("m/s",), "W/m2": ("W/m2", "W/m²"),
}
_UNIT_LOOKUP = {alias: canon for canon, aliases in UNIT_ALIASES.items() for alias in aliases}


def canonical_unit(payload_unit: Any, axis_label: Any = None) -> Optional[str]:
    """The canonical unit of a series: an explicit unit field first, else the
    parenthesized suffix of the display label ("price (Euros/MWh)" -> EUR/MWh),
    else None. Display labels are never units."""
    u = str(payload_unit).strip() if payload_unit else None
    if not u and axis_label:
        lab = str(axis_label).strip()
        m = re.search(r"\(([^()]+)\)\s*$", lab)
        if m:
            u = m.group(1).strip()
        elif lab in _UNIT_LOOKUP:
            u = lab            # a bare label that is exactly a known unit symbol is the unit
    if not u:
        return None
    return _UNIT_LOOKUP.get(u, u)


def _label_patterns(variable: str, unique_statistic: bool = False) -> List[str]:
    """Regular expressions that identify a fact's variable in text: the exact
    variable phrase; for counts, the counted things; for statistics the synonym
    with the value key, and the synonym alone when the statistic is unique in
    the reference pool."""
    var = str(variable)
    pats = [re.escape(var)]
    # A ramp is named "largest ramp-up" without its value key as often as with
    # it; its label must consume the phrase, or "largest" would be read as a
    # claim about the maximum.
    for ramp in ("largest ramp-up", "largest ramp-down"):
        if var.startswith(ramp + " of "):
            pats.append(rf"\b{re.escape(ramp)}\b")
    if var.startswith("number of "):
        pats.append(rf"\b{re.escape(var[len('number of '):])}\b")
    for stat, words in STATISTIC_WORDS.items():
        if var.startswith(stat + " "):
            key = var[len(stat) + 1:]
            syn = "|".join(re.escape(w) for w in words)
            pats.append(rf"(?:{syn})(?:\s+\w+){{0,3}}?\s+(?:of\s+)?{re.escape(key)}")
            pats.append(rf"{re.escape(key)}(?:\s+\w+){{0,3}}?\s+(?:{syn})")
            if unique_statistic:
                pats.append(rf"\b(?:{syn})\b")
    return pats


def _instants(text: str) -> List[str]:
    return [m.group(0) for m in DATETIME_RE.finditer(text)] + [m.group(0) for m in TIME_RE.finditer(DATETIME_RE.sub(" ", text))]


def bound_claims(text: str, facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Claims a delivered text makes about evidence facts, one per clause: the
    fact whose label the clause names (longest labels consumed first, every
    occurrence blanked), the nearest number as value, the token attached to
    it as unit, the instants of the same clause as time, and the polarity of
    the clause. A claim without an instant takes the single instant of an
    immediately following bare sentence. Source and Data quality lines are not
    claim text."""
    claims: List[Dict[str, Any]] = []
    stat_counts: Dict[str, int] = {}
    for f in facts:
        for stat in STATISTIC_WORDS:
            if str(f.get("variable", "")).startswith(stat + " "):
                stat_counts[stat] = stat_counts.get(stat, 0) + 1
    ordered = sorted(facts, key=lambda f: -len(str(f.get("variable", ""))))
    sentences = _sentences(strip_annotations(text))
    for si, sent in enumerate(sentences):
        s_norm = normalize_digits(sent)
        for clause in _clauses(s_norm):
            blanked = DATETIME_RE.sub(lambda x: " " * len(x.group(0)), clause)
            blanked = TIME_RE.sub(lambda x: " " * len(x.group(0)), blanked)
            blanked = REF_RE.sub(lambda x: " " * len(x.group(0)), blanked)
            nums = []
            for m in NUM_RE.finditer(blanked):
                tail = re.match(r"\s?([A-Za-z%µ€][\w/%.µ-]*)", blanked[m.end(1):])
                nums.append((m.start(1), m.end(1), m.group(1), (tail.group(1) if tail else None)))
            instants = _instants(clause)
            work = clause
            for f in ordered:
                stat = next((st for st in STATISTIC_WORDS if str(f.get("variable", "")).startswith(st + " ")), None)
                unique = bool(stat) and stat_counts.get(stat, 0) == 1
                hits = []
                for pat in _label_patterns(f.get("variable", ""), unique_statistic=unique):
                    hits += [(m.start(), m.end()) for m in re.finditer(pat, work, flags=re.IGNORECASE)]
                if not hits:
                    continue
                for (i, j) in hits:
                    work = work[:i] + " " * (j - i) + work[j:]
                if not nums:
                    continue
                first = min(hits)
                near = min(nums, key=lambda n: min(abs(n[0] - first[1]), abs(first[0] - n[1])))
                unit = near[3]
                if unit and unit.lower() in ("at", "on", "for", "in", "of", "and", "was", "is", "to", "the", "from", "it"):
                    unit = None
                # Polarity is judged on the span that covers the label and the value
                # ("is not 123"), not on trailing commentary ("..., not an estimate").
                lo, hi = min(first[0], near[0]), max(first[1], near[1])
                negated = bool(NEGATION_RE.search(clause[max(0, lo - 12):hi]))
                claims.append({"fact": f, "value": near[2], "unit": unit, "instants": list(instants),
                               "negated": negated, "sentence": sent})
        # a bare following sentence with exactly one instant and no claims supplies the time
        if si + 1 < len(sentences):
            nxt = normalize_digits(sentences[si + 1])
            nxt_inst = _instants(nxt)
            bare = not NUM_RE.search(REF_RE.sub(" ", TIME_RE.sub(" ", DATETIME_RE.sub(" ", nxt)))) and len(nxt_inst) == 1
            if bare:
                for c in claims:
                    if c["sentence"] == sent and not c["instants"]:
                        c["instants"] = list(nxt_inst)
    return claims


def _unit_eq(a: Optional[str], b: Optional[str]) -> bool:
    """Case-sensitive unit comparison through the alias table (EUR/mWh is not EUR/MWh)."""
    if not a or not b or a == "count" or b == "count":
        return True
    ca = _UNIT_LOOKUP.get(str(a).strip().rstrip(".,"), str(a).strip().rstrip(".,"))
    cb = _UNIT_LOOKUP.get(str(b).strip().rstrip(".,"), str(b).strip().rstrip(".,"))
    return ca == cb


def requirement_claim(fact: Dict[str, Any], claims: List[Dict[str, Any]], with_time: bool) -> Optional[Dict[str, Any]]:
    """The claim that communicates a fact: its label, the fact's value, a
    compatible unit, and, when required, the fact's instant in the same sentence."""
    for c in claims:
        if c["fact"] is not fact or c.get("negated"):
            continue
        if not is_grounded(c["value"], [float(fact["value"])] if isinstance(fact.get("value"), (int, float)) else []):
            continue
        if fact.get("unit") and c.get("unit") and not _unit_eq(c["unit"], fact["unit"]):
            continue
        if with_time:
            ft = fact.get("time")
            if not ft:
                continue
            ok = any(same_instant(i, ft) for i in c["instants"])
            if not ok:
                # a clock time alone binds when the fact's date is the only date in the sentence
                fdt = parse_instant(ft)
                ok = any(len(i) <= 8 and fdt is not None and i.startswith(f"{fdt.hour:02d}:{fdt.minute:02d}")
                         for i in c["instants"]) and any(len(i) >= 10 and same_instant(i[:10], ft[:10]) for i in c["instants"])
            if not ok:
                continue
        return c
    return None


def conflicting_claims(fact: Dict[str, Any], claims: List[Dict[str, Any]], satisfied: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Claims about the same fact that are incompatible with the satisfying
    claim: a different value, a negated statement of the same value, or a
    different instant for the same value. An answer that both asserts and
    contradicts a required result is not an unambiguous answer."""
    out = []
    for c in claims:
        if c["fact"] is not fact or c is satisfied:
            continue
        same_value = is_grounded(c["value"], [float(fact["value"])]) if isinstance(fact.get("value"), (int, float)) else False
        if not same_value:
            out.append(c)
        elif c.get("negated"):
            out.append(c)
        elif fact.get("time") and c["instants"] and not any(same_instant(i, fact["time"]) for i in c["instants"]):
            out.append(c)
    return out


def records_presented(items: List[Dict[str, Any]], text: str) -> int:
    """Distinct returned records communicated by the text, matched one to one.
    Distinct identifiers found in the text identify their records; repeating
    an identifier never adds a record. Then, for each distinct time mentioned
    in the text that no identified record carries, at most one unidentified
    record with that time is counted."""
    body = strip_annotations(text)
    # Identifiers are read from the text with every date and time span removed,
    # so a calendar year or an hour can never stand in for a record identity.
    id_text = TIME_RE.sub(" ", DATETIME_RE.sub(" ", normalize_digits(body)))
    ids_found = set()
    for it in items:
        rid = it.get("id")
        if rid is not None and re.search(rf"(?<![A-Za-z0-9_.:-]){re.escape(str(rid))}(?![A-Za-z0-9_:-])", id_text):
            ids_found.add(str(rid))
    identified = [it for it in items if str(it.get("id")) in ids_found]
    unidentified = [it for it in items if str(it.get("id")) not in ids_found]
    n = len(identified)
    times_with_id = {it.get("time") for it in identified}
    used = set()
    for it in unidentified:
        tm = it.get("time")
        if tm and tm not in used and tm not in times_with_id and time_present(tm, body):
            used.add(tm)
            n += 1
    return n


# Zero-count statements in words ("No voltage problems or overloaded lines",
# "no limits were violated"). A violation count of zero is often stated as an
# absence rather than as the number 0; these patterns read such a sentence as a
# claim that the named count is zero. Only an explicit negation within one
# sentence counts.
_SENT = r"[^.;!?]"
_ZERO_VOLTAGE = re.compile(rf"\b(?:no|none of the|zero)\b{_SENT}{{0,40}}?\bvoltage\b{_SENT}{{0,40}}?\b(?:violations?|violated|problems?|issues?|limits?)\b", re.I)
_ZERO_LOADING = re.compile(rf"\b(?:no|none of the|zero)\b{_SENT}{{0,40}}?\b(?:overloads?|overloaded|overloading|loading{_SENT}{{0,20}}?\b(?:violations?|violated|problems?|issues?|limits?))\b", re.I)
_ZERO_ALL = re.compile(rf"\b(?:no|zero)\s+(?:limit\s+|security\s+)?violations?\b(?!{_SENT}{{0,15}}\b(?:of|in)\b)", re.I)


def zero_count_claims(text: str) -> set:
    """Fact-label prefixes the text states to be zero in words."""
    out = set()
    t = text or ""
    if _ZERO_VOLTAGE.search(t):
        out.add("voltage violations")
    if _ZERO_LOADING.search(t):
        out.add("line overloads")
    if _ZERO_ALL.search(t):
        out.update({"voltage violations", "line overloads"})
    return out
