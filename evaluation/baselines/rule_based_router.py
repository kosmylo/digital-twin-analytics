"""Baseline B2: deterministic rule-based workflow engine (no language model).

Maps an operator request to a tool call through keyword and regex patterns plus
slot extraction. It runs under the SAME governance layer as the full system:
its selected tool and arguments go through the identical whitelist, schema
validation, approval gate, and deterministic summarization path. This isolates
what the language model contributes for a fixed governance layer.

The expected result, which the benchmark quantifies, is that B2 handles the
canonical phrasings well but degrades on paraphrases and cannot compose
multi-step workflows, while its governance compliance is identical to the full
system because governance is not part of the model.

This module is a pure function: parse(prompt) -> (tool_name, arguments) or None.
The release wires it behind /api/agent/chat_rulebased/ (guarded by
EVAL_BASELINES_ENABLED=1), where the returned (tool, args) is executed through
the normal governed execution path used by the main agent view.
"""

import re
from typing import Any, Dict, Optional, Tuple

# Canonical table and variable vocabulary, matched case-insensitively.
TABLE_KEYWORDS = {
    "day_ahead_prices": ["day-ahead price", "day ahead price", "market price", "price"],
    "total_load_actual": ["actual total load", "actual load", "load actual"],
    "total_load_day_ahead": ["day-ahead total load", "day ahead load", "forecast load"],
    "generation_forecast_day_ahead": ["scheduled generation", "generation forecast"],
    "ipto_1day_ahead_res_forecast": ["renewable forecast", "res forecast", "renewable generation"],
    "hydro_reservoir_storage": ["hydro", "reservoir", "stored energy"],
    "generation_forecast_windsolar": ["wind and solar", "wind", "solar"],
}
VARIABLE_FOR_TABLE = {
    "day_ahead_prices": "price",
    "total_load_actual": "actual_load",
    "total_load_day_ahead": "total_load",
    "generation_forecast_day_ahead": "scheduled_generation",
    "ipto_1day_ahead_res_forecast": "res_forecast",
    "hydro_reservoir_storage": "stored_energy",
    "generation_forecast_windsolar": "solar_dayahead",
}

DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
DATETIME_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})\b")
COUNT_RE = re.compile(r"\b(\d{1,3})\b")
LINES_RE = re.compile(r"lines?\s+([\d,\s]+)")


def _match_table(text: str) -> Optional[str]:
    t = text.lower()
    # Prefer the most specific (longest) keyword match.
    best = None
    best_len = 0
    for table, kws in TABLE_KEYWORDS.items():
        for kw in kws:
            if kw in t and len(kw) > best_len:
                best, best_len = table, len(kw)
    return best


def parse(prompt: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    t = prompt.lower()

    # Notifications
    if "notification" in t or "alert" in t:
        m = COUNT_RE.search(prompt)
        args = {"count": int(m.group(1))} if m else {}
        return "get_notifications", args

    # Network topology
    if ("topology" in t or ("bus" in t and "line" in t) or "grid model" in t
            or "network size" in t):
        return "network_topology", {}

    # Power flow with outages (approval-gated)
    if ("out of service" in t or "outage" in t or "take line" in t) and (
            "simulat" in t or "contingency" in t):
        dt = DATETIME_RE.search(prompt)
        lines_m = LINES_RE.search(t)
        lines = []
        if lines_m:
            lines = [int(x) for x in re.findall(r"\d+", lines_m.group(1))]
        if dt:
            return "simulate_with_line_outages", {
                "datetime": dt.group(1).replace("T", " "),
                "out_of_service_lines": lines,
            }

    # Plain power flow snapshot
    if "power flow" in t or ("simulat" in t and ("violation" in t or "limit" in t or "issue" in t)):
        dt = DATETIME_RE.search(prompt)
        if dt:
            return "simulate_scenario_hour", {"datetime": dt.group(1).replace("T", " ")}

    # Trigger forecasting jobs (approval-gated)
    if "trigger" in t and "load forecast" in t:
        return "trigger_day_ahead_total_load_forecast", {}
    if "trigger" in t and ("classification" in t or "security" in t):
        return "trigger_day_ahead_security_classification", {}

    # Time-series retrieval
    table = _match_table(t)
    if table and ("peak" in t or "maximum" in t or "highest" in t or "show" in t
                  or "report" in t or "give" in t or "what" in t):
        date_m = DATE_RE.search(prompt)
        if date_m:
            return "data_retrieval", {
                "table": table,
                "variable": VARIABLE_FOR_TABLE[table],
                "start_date": date_m.group(1),
            }

    # No rule matched: the router abstains. Under governance this yields no tool
    # call and the request is not served, which is the intended brittleness.
    return None


# Multi-step plans (baseline B2 with plans). A request is split into clauses at
# explicit sequencing words; each clause is routed by parse(), and a clause that
# asks to list the tables becomes the catalog call. The plan is the sequence of
# routed clauses in the order written. One clause, or no routable clause, falls
# back to the single-action router.
_SPLIT_RE = re.compile(r"(?:,?\s*\bthen\b\s*|;\s*|[.?!]\s+(?=[A-Z])|,?\s+and\s+(?=(?:also\s+)?(?:run|simulate|list|check|"
                       r"the peak|the highest|the maximum)\b))", re.IGNORECASE)
_CATALOG_RE = re.compile(r"\b(?:list|show|which)\b.*\b(?:available\s+)?tables\b", re.IGNORECASE)


def plan(prompt: str):
    """Ordered list of (tool, arguments) for a request, or None to abstain."""
    clauses = [c.strip(" ,.") for c in _SPLIT_RE.split(prompt or "") if c and c.strip(" ,.")]
    steps = []
    for c in clauses:
        if _CATALOG_RE.search(c) and not DATE_RE.search(c):
            steps.append(("get_tables_and_variables", {}))
            continue
        routed = parse(c)
        if routed is not None:
            steps.append(routed)
    if len(steps) >= 2:
        return steps
    single = parse(prompt)
    return [single] if single is not None else None


if __name__ == "__main__":
    tests = [
        "What was the peak load for actual total load on 2026-01-03?",
        "On 2026-01-02, when did day-ahead prices reach its maximum price?",
        "Run a power flow for 2026-01-04 18:00:00 and report any violations.",
        "Take lines 0, 3 out of service at 2026-01-02 03:00:00 and run the contingency simulation.",
        "Show me the 5 most recent notifications.",
        "First list the available tables, then report the peak price on 2026-01-02.",  # multi-step: expect partial
        "How's the grid looking today?",  # vague: expect abstain
    ]
    for q in tests:
        print(f"{q!r}\n  -> {parse(q)}\n")

