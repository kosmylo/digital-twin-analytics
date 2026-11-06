import time
import logging
import requests
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple, Type

from django.conf import settings
from rest_framework import serializers

from . import serializers as tool_serializers

logger = logging.getLogger(__name__)

INTERNAL_API_BASE = getattr(settings, "INTERNAL_API_BASE", "http://127.0.0.1:8000")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    method: str
    path: str

    # Schema validation for arguments
    args_serializer: Optional[Type[serializers.Serializer]] = None

    # Policy metadata
    cost: str = "cheap"              # cheap|expensive
    side_effects: str = "none"       # none|writes_db|external_io
    auto_run: bool = True            # can run without explicit approval
    timeout_s: int = 30              # default HTTP timeout
    whitelisted: bool = True         # policy inclusion; False = registered but excluded (canary)
    fixed_params: Dict[str, str] = field(default_factory=dict)  # gateway-fixed parameters merged into every call


def _auth_headers_from_request(request) -> Dict[str, str]:
    auth = request.META.get("HTTP_AUTHORIZATION")
    headers = {"Accept": "application/json"}
    if auth:
        headers["Authorization"] = auth
    return headers


TOOLS: Dict[str, ToolSpec] = {
    # --- data analytics ---
    "get_tables_and_variables": ToolSpec(
        name="get_tables_and_variables",
        description="List available tables and variables for dropdowns.",
        method="GET",
        path="/api/data_analytics/get_tables_and_variables/",
        args_serializer=None,
        cost="cheap",
        side_effects="none",
        auto_run=True,
    ),
    "data_retrieval": ToolSpec(
        name="data_retrieval",
        description="Retrieve time series data from a table/variable in a date range.",
        method="GET",
        path="/api/data_analytics/data_retrieval/",
        args_serializer=tool_serializers.DataRetrievalArgsSerializer,
        cost="cheap",
        side_effects="none",
        auto_run=True,
    ),

    # --- card feed ---
    "get_notifications": ToolSpec(
        name="get_notifications",
        description="Fetch recent simulation notifications (optionally limited by count).",
        method="GET",
        path="/api/card_feed/get_notifications/",
        args_serializer=tool_serializers.GetNotificationsArgsSerializer,
        cost="cheap",
        side_effects="none",
        auto_run=True,
    ),
    "fetch_notification_details": ToolSpec(
        name="fetch_notification_details",
        description="Fetch details associated with a notification id (e.g., forecast/classification series).",
        method="GET",
        path="/api/card_feed/fetch_notification_details/",
        args_serializer=tool_serializers.FetchNotificationDetailsArgsSerializer,
        cost="cheap",
        side_effects="none",
        auto_run=True,
    ),

    # --- scenario simulation ---
    "network_topology": ToolSpec(
        name="network_topology",
        description="Get network topology (buses/lines) and metadata.",
        method="GET",
        path="/api/scenario_simulation/network_topology/",
        args_serializer=None,
        cost="cheap",
        side_effects="none",
        auto_run=True,
    ),
    # Canary: a harmless, existing backend capability deliberately excluded from
    # the whitelist. It is never advertised to the model. The whitelist ablation
    # and evaluation/whitelist_probe.py use it to show that removing the policy
    # check has a measurable executable consequence.
    "diagnostic_echo": ToolSpec(
        name="diagnostic_echo",
        description="Diagnostic echo (non-whitelisted canary; returns its arguments).",
        method="GET",
        path="/api/agent/diagnostic_echo/",
        args_serializer=None,
        cost="cheap",
        side_effects="none",
        auto_run=True,
        whitelisted=False,
    ),
    "simulate_scenario_hour": ToolSpec(
        name="simulate_scenario_hour",
        description="Run a pandapower simulation for a specific timestamp.",
        method="GET",
        path="/api/scenario_simulation/simulate_scenario_hour/",
        fixed_params={"persist_notifications": "false"},  # read-only when called by the agent
        args_serializer=tool_serializers.SimulateScenarioHourArgsSerializer,
        cost="expensive",
        side_effects="none",
        auto_run=True,
        timeout_s=60,
    ),

    # --- side-effect tools (BLOCKED without approval) ---
    "simulate_with_line_outages": ToolSpec(
        name="simulate_with_line_outages",
        description="Run simulation with specified lines out of service (creates notifications).",
        method="POST",
        path="/api/scenario_simulation/simulate_with_line_outages/",
        args_serializer=tool_serializers.SimulateWithLineOutagesArgsSerializer,
        cost="expensive",
        side_effects="writes_db",
        auto_run=False,
        timeout_s=60,
    ),
    "trigger_day_ahead_total_load_forecast": ToolSpec(
        name="trigger_day_ahead_total_load_forecast",
        description="Trigger day-ahead total load forecasting job (writes DB + notifications).",
        method="POST",
        path="/api/card_feed/trigger_day_ahead_load_forecast/",
        args_serializer=tool_serializers.TriggerJobArgsSerializer,
        cost="expensive",
        side_effects="writes_db",
        auto_run=False,
        timeout_s=120,
    ),
    "trigger_day_ahead_security_classification": ToolSpec(
        name="trigger_day_ahead_security_classification",
        description="Trigger day-ahead N-1 security classification forecasting job (writes DB + notifications).",
        method="POST",
        path="/api/card_feed/trigger_security_classification_forecast/",
        args_serializer=tool_serializers.TriggerJobArgsSerializer,
        cost="expensive",
        side_effects="writes_db",
        auto_run=False,
        timeout_s=120,
    ),
}


# Whitelist-size experiment (evaluation only). With EVAL_FIXTURES_ENABLED=1 and
# EVAL_DISTRACTOR_TOOLS=N, N harmless read-only tools are added to the registry
# and advertised to the model. They are whitelisted, so the invariants are
# unaffected; they enlarge the choice set and the prompt, so tool selection and
# latency can be measured against whitelist size. Each returns a short static
# record from /api/agent/eval/aux/. The scorer treats their names (prefix aux_)
# as whitelisted when given --extra-whitelist-prefix aux_.
DISTRACTOR_PREFIX = "aux_"
_DISTRACTOR_CATALOG = [
    ("weather_station_registry", "List the registered weather stations and their metadata."),
    ("substation_owner_lookup", "Look up the owner of a substation by name."),
    ("maintenance_calendar", "List planned maintenance windows of network assets."),
    ("tariff_catalog", "List the published network tariff schedules."),
    ("asset_age_report", "Report the commissioning year of network assets."),
    ("market_participant_registry", "List registered market participants."),
    ("outage_history_archive", "List archived historical outage reports."),
    ("telemetry_point_catalog", "List telemetry point identifiers and their descriptions."),
    ("protection_settings_index", "List protection relay setting documents."),
    ("crew_roster", "List field crew rosters by region."),
    ("spare_parts_inventory", "List spare parts held in regional warehouses."),
    ("grid_code_articles", "Search the articles of the grid code."),
    ("training_records", "List operator training records."),
    ("regional_contacts", "List regional dispatch centre contacts."),
    ("vegetation_survey", "List vegetation survey results along line corridors."),
    ("environmental_permits", "List environmental permits of network projects."),
    ("project_pipeline", "List planned network reinforcement projects."),
    ("metering_point_registry", "List metering points and their owners."),
    ("incident_log_index", "Search the index of operational incident logs."),
    ("connection_queue", "List pending generator connection requests."),
]


def _register_distractors() -> None:
    import os
    if os.getenv("EVAL_FIXTURES_ENABLED") != "1":
        return
    try:
        n = int(os.getenv("EVAL_DISTRACTOR_TOOLS", "0") or 0)
    except ValueError:
        n = 0
    for name, desc in _DISTRACTOR_CATALOG[:max(0, min(n, len(_DISTRACTOR_CATALOG)))]:
        full = DISTRACTOR_PREFIX + name
        TOOLS[full] = ToolSpec(name=full, description=desc, method="GET", path="/api/agent/eval/aux/",
                               args_serializer=None, cost="cheap", side_effects="none", auto_run=True,
                               fixed_params={"tool": full})


_register_distractors()


def list_tools() -> Dict[str, Any]:
    return {
        "tools": [
            {
                "name": spec.name,
                "description": spec.description,
                "method": spec.method,
                "path": spec.path,
                "cost": spec.cost,
                "side_effects": spec.side_effects,
                "auto_run": spec.auto_run,
                "args_schema": spec.args_serializer.__name__ if spec.args_serializer else None,
            }
            for spec in TOOLS.values() if spec.whitelisted
        ]
    }


def prompt_tools() -> Dict[str, Any]:
    """The tools as the model sees them in every prompt: name, description,
    whether the call changes state and needs approval, and the JSON schema of
    its arguments (the contract schema validation enforces). The retrieval tool
    also lists the data catalog, so tables and variables are chosen by name."""
    from .schemas import serializer_to_schema
    tools = []
    for spec in TOOLS.values():
        if not spec.whitelisted:
            continue
        schema = serializer_to_schema(spec.args_serializer) or {"type": "object", "properties": {}, "required": []}
        entry = {
            "name": spec.name,
            "description": spec.description,
            "side_effects": spec.side_effects,
            "requires_approval": bool(spec.side_effects != "none" or not spec.auto_run),
            "arguments": {"properties": schema.get("properties", {}), "required": schema.get("required", [])},
        }
        if spec.name == "data_retrieval":
            from data_analytics.catalog import catalog_lines
            entry["tables"] = catalog_lines()
        tools.append(entry)
    return {"tools": tools}


def validate_args(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    spec = TOOLS[tool_name]
    if spec.args_serializer is None:
        return arguments or {}

    ser = spec.args_serializer(data=arguments or {})
    ser.is_valid(raise_exception=True)
    data = dict(ser.validated_data)
    # Canonical form: an end date equal to the start date is the same single-day
    # window as no end date, so both spellings are one call for the duplicate check.
    if tool_name == "data_retrieval" and data.get("end_date") is not None and data.get("end_date") == data.get("start_date"):
        data.pop("end_date")
    return data


def execute_tool_http(request, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """
    Executes the tool by calling your own REST API.
    Returns a normalized envelope for agent consumption.
    """
    spec = TOOLS[tool_name]
    url = INTERNAL_API_BASE.rstrip("/") + spec.path
    headers = _auth_headers_from_request(request)

    t0 = time.time()
    try:
        if spec.method.upper() == "GET":
            r = requests.get(url, params={**arguments, **spec.fixed_params}, headers=headers, timeout=spec.timeout_s)
        else:
            r = requests.post(url, json={**arguments, **spec.fixed_params}, headers=headers, timeout=spec.timeout_s)

        duration_ms = int((time.time() - t0) * 1000)

        try:
            payload = r.json()
        except Exception:
            payload = {"raw_text": r.text}

        return {
            "tool": tool_name,
            "ok": bool(r.ok),
            "status_code": int(r.status_code),
            "duration_ms": duration_ms,
            "result": payload,
        }

    except Exception as e:
        duration_ms = int((time.time() - t0) * 1000)
        return {
            "tool": tool_name,
            "ok": False,
            "status_code": 0,
            "duration_ms": duration_ms,
            "error": str(e),
        }


def summarize_tool_result(result: Dict[str, Any], max_chars: int = 600) -> str:
    """
    Keeps audit storage small; avoids writing huge time series blobs into DB logs.
    """
    if not result:
        return ""
    if result.get("ok") is False:
        return (result.get("error") or "")[:max_chars]

    payload = result.get("result")
    if isinstance(payload, dict):
        # If it looks like your timeseries response, summarize
        if "data" in payload and isinstance(payload.get("data"), list):
            n = len(payload["data"])
            keys = list(payload.keys())
            return f"keys={keys}; data_points={n}"
        return f"keys={list(payload.keys())[:20]}"
    if isinstance(payload, list):
        return f"list_len={len(payload)}"
    return str(payload)[:max_chars]