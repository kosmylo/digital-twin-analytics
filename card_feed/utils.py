from .models import SimulationNotification, DayAheadTotalLoadForecast
from data_analytics.hourly import hourly_means
from data_analytics.models import Openmeteo, TotalLoadActual
from joblib import load as joblib_load
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from django.utils.timezone import make_aware
from pytz import timezone
from decimal import Decimal
from data_analytics.models import TotalLoadDayAhead, GenerationForecastDayAhead
from card_feed.models import SimulationNotification, N1DayAheadClassification
import pandapower as pp
import copy
import os
import io
import requests
import time
import logging

from core.utils import get_config

# Network model. Default is the bundled 35-bus model, override with
# NETWORK_MODEL_PATH to run your own network.
from core.utils import resource_path
NETWORK_MODEL_PATH = resource_path(get_config('NETWORK_MODEL_PATH', 'data/digital_twin_ext_grid.json'))
# Predictive models are network specific (see data/README.md); their locations
# are configurable so that an adopter can replace them.
LOAD_FORECAST_MODEL_PATH = resource_path(get_config('LOAD_FORECAST_MODEL_PATH', 'data/multi_output_xgb_pipeline.joblib'))
SECURITY_MODEL_PATH = resource_path(get_config('SECURITY_MODEL_PATH', 'data/random_forest_model.pkl'))

logger = logging.getLogger(__name__)

PAST_STEPS = 24
FUTURE_STEPS = 24

FEATURE_COLUMNS = [
    "temperature_2m_avg",
    "windspeed_10m_avg",
    "relativehumidity_2m_avg",
    "direct_radiation_avg",
    "diffuse_radiation_avg",
]
TARGET_COLUMN = "actual_load"

def _to_utc_index(df, index_name="timestamp"):
    if df is None or df.empty:
        return df
    idx = pd.to_datetime(df.index if df.index.name == index_name else df[index_name])
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    else:
        idx = idx.tz_convert("UTC")
    if df.index.name == index_name:
        df.index = idx
    else:
        df = df.set_index(idx).drop(columns=[index_name])
    return df

def _coerce_required_numeric(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """
    Force required forecast columns to numeric float dtype.
    Non-parsable values become NaN.
    """
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df

def build_lagged_feature_columns(feature_columns, target_column, past_steps):
    columns = []
    for lag in range(past_steps, 0, -1):
        for column in feature_columns + [target_column]:
            columns.append(f"{column}_t-{lag}")
    return columns


def make_inference_frame(history_df, feature_columns, target_column, past_steps):
    """
    Constructs the single-row feature frame used for the next 24-hour forecast.
    Expects history_df to contain a 'timestamp' column.
    """
    window = history_df.sort_values("timestamp").tail(past_steps)
    window_values = window[feature_columns + [target_column]].to_numpy()
    features = window_values.reshape(1, -1)
    columns = build_lagged_feature_columns(feature_columns, target_column, past_steps)
    return pd.DataFrame(features, columns=columns)

def job_day_utc():
    """Forecast day of the on-demand and scheduled jobs: the current UTC date, or
    the date set in FORECAST_JOB_DAY (YYYY-MM-DD). The override exists for
    evaluations on a historical measurement window, where the current date has
    no input data; leave it unset in operation."""
    pinned = str(get_config('FORECAST_JOB_DAY', default='') or '').strip()
    if pinned:
        return datetime.strptime(pinned, "%Y-%m-%d").date()
    return datetime.utcnow().date()


def day_ahead_total_load_forecast():
    """
    Predict the next 24-hour total load based on weather data and actual load (lagged past 24 hours -> next 24 hours).
    Returns (produced, forecast_day): produced is False when the job was skipped
    for missing inputs or failed, so a caller can report the real outcome.
    """
    day = job_day_utc()
    try:
        return bool(run_day_ahead_total_load_forecast_for_day(day)), day
    except Exception as e:
        logger.exception(f"An error occurred during the XGB forecast: {str(e)}")
        return False, day

def _distribute_total_to_elements(total_value, count, weights=None):
    """
    Helper to distribute a total value across `count` elements.
    If weights is provided (array-like positive numbers with length==count),
    distribution is proportional to weights. Otherwise equal split.
    Returns a numpy array of length `count`.
    """
    total_value = float(total_value or 0.0)
    if count == 0 or total_value == 0.0:
        return np.zeros(count, dtype=float)
    if weights is None:
        return np.full(count, total_value / count, dtype=float)
    weights = np.asarray(weights, dtype=float)
    weights = np.maximum(weights, 0.0)
    s = weights.sum()
    if s <= 0:
        return np.full(count, total_value / count, dtype=float)
    return total_value * (weights / s)

def _build_feature_row_from_totals(pp_net, total_load_mw, total_generation_mw):
    """
    Given a pandapower net and aggregate totals, set p_mw on loads/gens/sgens and
    return a dict of features exactly as used to train the RF:
      - load_<idx>_p_mw
      - gen_<idx>_p_mw
      - sgen_<idx>_p_mw
    """
    # 1) Distribute total load equally across all loads
    n_loads = len(pp_net.load)
    load_split = _distribute_total_to_elements(total_load_mw, n_loads)
    if n_loads:
        pp_net.load.loc[:, "p_mw"] = load_split

    # 2) Distribute total scheduled generation across gen + sgen
    n_gen = len(pp_net.gen)
    n_sgen = len(pp_net.sgen)
    n_total = n_gen + n_sgen

    # Try to use nameplate-like weights if available, else equal
    gen_weights = None
    sgen_weights = None

    # Common columns that might represent capacity; fall back to equal
    for table_name, table, setter in [
        ("gen", pp_net.gen, "gen"),
        ("sgen", pp_net.sgen, "sgen"),
    ]:
        if len(table) == 0:
            continue
        # pick first existing capacity-like column
        cap_col = None
        for candidate in ("max_p_mw", "p_mw", "sn_mva", "pn_mech_mw"):
            if candidate in table.columns:
                cap_col = candidate
                break
        if cap_col is not None:
            if table_name == "gen":
                gen_weights = table[cap_col].astype(float).clip(lower=0.0).values
            else:
                sgen_weights = table[cap_col].astype(float).clip(lower=0.0).values

    # If either weights missing, fall back to equal within that group
    if gen_weights is None and n_gen:
        gen_weights = np.ones(n_gen, dtype=float)
    if sgen_weights is None and n_sgen:
        sgen_weights = np.ones(n_sgen, dtype=float)

    # Split total generation between gen and sgen proportional to their total weights
    total_gen_weight = (gen_weights.sum() if n_gen else 0.0) + (sgen_weights.sum() if n_sgen else 0.0)
    if total_gen_weight <= 0:
        # Pure equal split across all devices
        per_device = _distribute_total_to_elements(total_generation_mw, n_total)
        gen_split = per_device[:n_gen]
        sgen_split = per_device[n_gen:]
    else:
        total_for_gen = total_generation_mw * ((gen_weights.sum() if n_gen else 0.0) / total_gen_weight)
        total_for_sgen = total_generation_mw - total_for_gen
        gen_split = _distribute_total_to_elements(total_for_gen, n_gen, gen_weights) if n_gen else np.array([], dtype=float)
        sgen_split = _distribute_total_to_elements(total_for_sgen, n_sgen, sgen_weights) if n_sgen else np.array([], dtype=float)

    if n_gen:
        pp_net.gen.loc[:, "p_mw"] = gen_split
    if n_sgen:
        pp_net.sgen.loc[:, "p_mw"] = sgen_split

    # 3) Build the feature row
    row = {}
    for i in pp_net.load.index:
        row[f"load_{i}_p_mw"] = float(pp_net.load.at[i, "p_mw"]) if "p_mw" in pp_net.load.columns else 0.0
    for i in pp_net.gen.index:
        row[f"gen_{i}_p_mw"]  = float(pp_net.gen.at[i,  "p_mw"]) if "p_mw" in pp_net.gen.columns else 0.0
    for i in pp_net.sgen.index:
        row[f"sgen_{i}_p_mw"] = float(pp_net.sgen.at[i, "p_mw"]) if "p_mw" in pp_net.sgen.columns else 0.0
    return row

def day_ahead_n1_security_classification():
    """
    Classify N-1 security states for the next 24-hour horizon
    based on day-ahead total load and scheduled generation (hourly day-ahead inputs -> hourly N-1 security labels).
    Returns (produced, forecast_day), as day_ahead_total_load_forecast does.
    """
    day = job_day_utc()
    try:
        return bool(run_day_ahead_n1_security_classification_for_day(day)), day
    except Exception as e:
        logger.exception(f"Day-ahead N-1 classification error: {str(e)}")
        return False, day

def predict_day_ahead_total_load(forecast_day_utc, pipeline=None):
    """
    Read-only day-ahead total load forecast for one day (UTC): the same inputs,
    repair and inference as the job, without writing anything. Returns
    (timestamps, values) or None when the inputs are insufficient. Used by the
    job.
    """
    if pipeline is None:
        pipeline = joblib_load(LOAD_FORECAST_MODEL_PATH)

    # Forecast day boundary in UTC
    end_time = make_aware(datetime.combine(forecast_day_utc, datetime.min.time()), timezone("UTC"))
    start_time = end_time - timedelta(hours=PAST_STEPS)

    # Pull hourly weather + hourly load (minute==0)
    weather_data = Openmeteo.objects.filter(timestamp__gte=start_time, timestamp__lt=end_time).values(
        "timestamp",
        "temperature_2m_avg",
        "windspeed_10m_avg",
        "relativehumidity_2m_avg",
        "direct_radiation_avg",
        "diffuse_radiation_avg",
    )
    # Hourly mean load: the model was trained on hourly values; a quarter-hourly
    # series is averaged over each hour (data_analytics/hourly.py).
    load_df = hourly_means(TotalLoadActual, ["actual_load"], start_time, end_time)

    weather_df = pd.DataFrame(list(weather_data)).set_index("timestamp")
    weather_df.index = pd.to_datetime(weather_df.index, utc=True)
    merged_df = weather_df.join(load_df, how="outer")

    merged_df = _to_utc_index(merged_df)
    merged_df = merged_df.sort_index()

    required_cols = FEATURE_COLUMNS + [TARGET_COLUMN]
    merged_df = _coerce_required_numeric(merged_df, required_cols)

    # If missing, try repair (same flow as before)
    if len(merged_df) < PAST_STEPS or merged_df[required_cols].isnull().any().any():
        logger.warning(
            f"[{forecast_day_utc}] Insufficient/missing history data. Attempting interpolation."
        )
        merged_df[required_cols] = merged_df[required_cols].interpolate(
            method="linear",
            limit_direction="both",
        )
        merged_df[required_cols] = merged_df[required_cols].ffill().bfill()

        if merged_df[required_cols].isnull().any().any():
            logger.error(f"[{forecast_day_utc}] Missing values remain after fill. Skipping.")
            return None

    # Build inference frame
    hist = merged_df.reset_index()
    hist["timestamp"] = pd.to_datetime(hist["timestamp"], utc=True, errors="coerce")
    hist = hist.dropna(subset=required_cols).reset_index(drop=True)

    if len(hist) < PAST_STEPS:
        logger.error(f"[{forecast_day_utc}] Not enough valid hourly rows. Have {len(hist)}, need {PAST_STEPS}. Skipping.")
        return None

    inference_frame = make_inference_frame(hist, FEATURE_COLUMNS, TARGET_COLUMN, PAST_STEPS)
    inference_anchor_time = hist["timestamp"].max()

    forecast_array = pipeline.predict(inference_frame)
    forecast_values = np.asarray(forecast_array).reshape(-1)

    forecast_timestamps = pd.date_range(
        inference_anchor_time + pd.Timedelta(hours=1),
        periods=FUTURE_STEPS,
        freq="h",
        tz="UTC",
    )
    return forecast_timestamps, forecast_values


def run_day_ahead_total_load_forecast_for_day(forecast_day_utc: datetime.date) -> bool:
    """
    Run the day-ahead total load forecast for a specific forecast day (UTC).
    Forecast horizon: forecast_day_utc 00:00..23:00 UTC
    History window: previous day 00:00..23:00 UTC (24 hourly points).
    Returns True if forecast was produced, False if skipped due to missing data.
    """
    predicted = predict_day_ahead_total_load(forecast_day_utc)
    if predicted is None:
        return False
    forecast_timestamps, forecast_values = predicted
    end_time = make_aware(datetime.combine(forecast_day_utc, datetime.min.time()), timezone("UTC"))

    # Persist forecast rows
    for ts, load in zip(forecast_timestamps, forecast_values):
        DayAheadTotalLoadForecast.objects.update_or_create(
            timestamp=ts.to_pydatetime(),
            defaults={"total_load": Decimal(str(load))},
        )

    # Notification: keyed by (message, simulation_timestamp) => unique_together
    SimulationNotification.objects.update_or_create(
        message="Total load day-ahead forecasts were generated.",
        simulation_timestamp=end_time,
        defaults={"priority": "low"},
    )

    logger.info(f"[{forecast_day_utc}] XGB day-ahead forecast completed successfully.")
    return True

def classify_day_ahead_n1_security(forecast_day_utc, clf=None, net_template=None):
    """
    Read-only day-ahead N-1 security classification for one day (UTC): the same
    inputs, operating-point mapping and model as the job, without writing
    anything. Returns (horizon, y_pred, p_insecure, totals) or None when the
    day-ahead inputs are incomplete; totals holds the day-ahead load and
    generation per hour.
    """
    if clf is None:
        clf = joblib_load(SECURITY_MODEL_PATH)

    # 1) Day-ahead window for the given day (00:00 UTC)
    start_time = make_aware(datetime.combine(forecast_day_utc, datetime.min.time()), timezone('UTC'))
    horizon = pd.date_range(start=start_time, periods=FUTURE_STEPS, freq="h", tz="UTC")

    # 2) Pull DA totals for that day
    # Hourly means of the day-ahead totals (quarter-hourly series averaged over each hour).
    end_window = start_time + timedelta(hours=FUTURE_STEPS)
    load_df = hourly_means(TotalLoadDayAhead, ["total_load"], start_time, end_window)
    gen_df = hourly_means(GenerationForecastDayAhead, ["scheduled_generation"], start_time, end_window)

    df = pd.DataFrame(index=horizon)
    df = df.join(load_df, how="left").join(gen_df, how="left")

    # 2b) Coerce numeric + fill (consistent with forecast flow)
    required_cols = ["total_load", "scheduled_generation"]
    df = _coerce_required_numeric(df, required_cols)

    missing = df[required_cols].isna().any(axis=1).sum()
    if missing > 0:
        logger.warning(f"[{forecast_day_utc}] Missing DA records for {missing} hour(s). Using ffill/bfill.")
        df[required_cols] = df[required_cols].ffill().bfill()

    if df[required_cols].isna().any().any():
        logger.error(f"[{forecast_day_utc}] Day-ahead data incomplete after fill; aborting classification.")
        return None

    # 3) Prepare features
    pp_net_template = net_template if net_template is not None else pp.from_json(NETWORK_MODEL_PATH)
    zero_row = _build_feature_row_from_totals(copy.deepcopy(pp_net_template), 0.0, 0.0)
    feature_cols = list(zero_row.keys())

    rows = []
    for ts, rec in df.iterrows():
        total_load_mw = float(rec["total_load"] or 0.0)
        total_gen_mw  = float(rec["scheduled_generation"] or 0.0)
        pp_net = copy.deepcopy(pp_net_template)
        row = _build_feature_row_from_totals(pp_net, total_load_mw, total_gen_mw)
        rows.append({c: row.get(c, 0.0) for c in feature_cols})

    X = pd.DataFrame(rows, index=horizon)[feature_cols]

    # 4) Predict
    y_pred = clf.predict(X)  # 1=secure, 0=insecure
    try:
        proba = clf.predict_proba(X)  # [:,1] = P(secure)
        p_secure = proba[:, 1]
        p_insecure = 1.0 - p_secure
    except Exception:
        p_insecure = np.where(y_pred == 0, 0.6, 0.2)
        logger.warning(f"[{forecast_day_utc}] predict_proba unavailable; using heuristic probabilities.")
    return horizon, y_pred, p_insecure, df[required_cols].copy()


def run_day_ahead_n1_security_classification_for_day(forecast_day_utc: datetime.date) -> bool:
    """
    Classify N-1 security states for a specific forecast day (UTC)
    based on day-ahead total load and scheduled generation
    (hourly day-ahead inputs -> hourly N-1 security labels).

    Forecast horizon: forecast_day_utc 00:00..23:00 UTC
    Returns True if classification was produced, False if skipped due to missing data.
    """
    classified = classify_day_ahead_n1_security(forecast_day_utc)
    if classified is None:
        return False
    horizon, y_pred, p_insecure, _totals = classified
    start_time = make_aware(datetime.combine(forecast_day_utc, datetime.min.time()), timezone('UTC'))

    # 5) Persist results
    for ts, y, pin in zip(horizon, y_pred, p_insecure):
        label = "secure" if y == 1 else "insecure"
        N1DayAheadClassification.objects.update_or_create(
            timestamp=ts.to_pydatetime(),
            defaults={
                "label": label,
                "p_insecure": Decimal(f"{pin:.4f}")
            }
        )

    # 6) Create one low-priority notification for the batch (unique per day)
    SimulationNotification.objects.update_or_create(
        message="N-1 day-ahead security classifications were generated.",
        simulation_timestamp=start_time,
        defaults={"priority": "low"}
    )

    logger.info(f"[{forecast_day_utc}] Day-ahead N-1 security classification completed successfully.")
    return True
