"""Hourly values of measurement series whose sampling interval is an hour or finer.

ENTSO-E series moved from hourly to quarter-hourly market time units in late
2025. The forecasting and classification models were trained on hourly values,
and the snapshot simulation combines total load with hourly generation, so these
paths read the hourly mean over [hour, hour + 1 h). For an hourly series the mean
is the single sample, so hourly data reads exactly as before. A field with no
finite sample in the hour stays missing, never zero.
"""

from datetime import timedelta
from typing import Iterable, Optional

import pandas as pd


def hourly_means(model, fields: Iterable[str], start, end) -> pd.DataFrame:
    """Hourly means of the given fields over [start, end), indexed by the hour
    start in UTC; hours without any sample are absent."""
    fields = list(fields)
    rows = list(model.objects.filter(timestamp__gte=start, timestamp__lt=end).values("timestamp", *fields))
    if not rows:
        return pd.DataFrame(columns=fields, index=pd.DatetimeIndex([], tz="UTC", name="timestamp"))
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index("timestamp").sort_index()
    for f in fields:
        df[f] = pd.to_numeric(df[f], errors="coerce")
    out = df[fields].resample("1h", label="left", closed="left").mean()
    return out.dropna(how="all")


def hour_record(model, hour_start):
    """An unsaved instance of the model holding the hourly mean of every numeric
    field over [hour_start, hour_start + 1 h), or None when the hour has no row."""
    fields = [f.name for f in model._meta.fields
              if f.name != "timestamp" and f.get_internal_type() in ("DecimalField", "FloatField", "IntegerField", "BigIntegerField")]
    df = hourly_means(model, fields, hour_start, hour_start + timedelta(hours=1))
    if df.empty:
        return None
    row = df.iloc[0]
    values = {f: (None if pd.isna(row[f]) else float(row[f])) for f in fields}
    return model(timestamp=hour_start, **values)


def first_value(record, field: str) -> Optional[float]:
    v = getattr(record, field, None) if record is not None else None
    return None if v is None else float(v)
