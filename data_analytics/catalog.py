"""The data catalog: every measurement table the retrieval tool accepts, with
its variables, their unit and a one-line description.

It is built from the unmanaged models, without a database query, so every
instance shows the same catalog. The prompt lists it with the retrieval tool,
so the model selects a table and a variable by name instead of guessing them.
Describe your own tables in TABLE_DESCRIPTIONS; a table without a description
is listed by its name and variables.
"""

from typing import Dict, List

from django.apps import apps

TABLE_DESCRIPTIONS: Dict[str, str] = {
    "day_ahead_prices": "day-ahead market price",
    "total_load_actual": "measured total system load",
    "total_load_day_ahead": "day-ahead forecast of the total system load",
    "total_load_week_ahead": "week-ahead forecast of the minimum and maximum total load",
    "total_load_month_ahead": "month-ahead forecast of the minimum and maximum total load",
    "total_load_year_ahead": "year-ahead forecast of the minimum and maximum total load",
    "generation_forecast_day_ahead": "day-ahead forecast of the total scheduled generation",
    "generation_forecast_windsolar": "ENTSO-E day-ahead and intraday forecasts of wind and solar generation",
    "actual_generation_per_type": "measured generation per production type",
    "crossborder_flows": "measured cross-border physical flows, columns <from>_<to>",
    "hydro_reservoir_storage": "energy stored in hydro reservoirs, weekly",
    "actual_generation_per_generation_unit": "measured generation per generating unit (variable: unit identifier)",
    "ipto_1day_ahead_load_forecast": "IPTO day-ahead load forecast",
    "ipto_2day_ahead_load_forecast": "IPTO two-day-ahead load forecast",
    "ipto_3intraday_load_forecast": "IPTO intraday load forecast",
    "ipto_1day_ahead_res_forecast": "IPTO day-ahead forecast of total renewable generation",
    "ipto_2day_ahead_res_forecast": "IPTO two-day-ahead forecast of renewable generation",
    "ipto_3intraday_res_forecast": "IPTO intraday forecast of renewable generation",
    "ipto_week_ahead_load_forecast": "IPTO week-ahead load forecast",
    "ipto_net_interconnection_flows": "IPTO net flows per interconnection",
    "ipto_res_injections": "IPTO renewable injections (variable: injection identifier)",
    "ipto_unit_production_and_system_facts": "IPTO unit production and system facts (variable: point identifier)",
    "ipto_daily_energy_balance": "IPTO daily energy balance",
    "openmeteo": "weather averaged over the network area",
    "day_ahead_total_load_forecast": "day-ahead total load forecast produced by this system's forecasting job",
    "n1_day_ahead_classification": "day-ahead N-1 security labels produced by this system's classification job",
}

# Canonical unit of every variable; MW unless listed (the retrieval endpoint
# and the governance layer's renderer read the same table).
UNIT_BY_VARIABLE: Dict[str, str] = {
    "temperature_2m_avg": "degC", "windspeed_10m_avg": "m/s", "relativehumidity_2m_avg": "%",
    "direct_radiation_avg": "W/m2", "diffuse_radiation_avg": "W/m2", "price": "EUR/MWh",
    "stored_energy": "MWh",
}


def unit_of(variable: str) -> str:
    return UNIT_BY_VARIABLE.get(variable, "MW")


def catalog() -> Dict[str, Dict[str, object]]:
    """{table: {"variables": [...], "description": ...}} for every model of data_analytics."""
    out: Dict[str, Dict[str, object]] = {}
    for model in apps.get_app_config("data_analytics").get_models():
        table = model._meta.db_table
        names = [f.name for f in model._meta.fields if f.name not in ("timestamp", "value", "target_timestamp")]
        if table == "ipto_week_ahead_load_forecast":
            names = ["load_forecast"]
        if "point_id" in names:
            names = ["<identifier listed by get_tables_and_variables>"]
        out[table] = {"variables": names, "description": TABLE_DESCRIPTIONS.get(table, "")}
    return out


def catalog_lines() -> Dict[str, str]:
    """The catalog in the compact form the prompt shows: table -> 'variables [units]: description'."""
    lines: Dict[str, str] = {}
    for table, entry in catalog().items():
        variables: List[str] = list(entry["variables"])  # type: ignore[arg-type]
        units = sorted({unit_of(v) for v in variables if not v.startswith("<")})
        text = ", ".join(variables) + (f" [{', '.join(units)}]" if units else "")
        if entry["description"]:
            text += f": {entry['description']}"
        lines[table] = text
    return lines
