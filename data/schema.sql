-- Schema for the digital twin MEASUREMENT database (the 'default' alias).
--
-- Creates the measurement tables the analytics backend reads. Application
-- tables (users, sessions, audit, notifications, generated forecasts, cache)
-- live in the application database and are created by Django migrations.
-- Timestamps are TIMESTAMP columns; normalize your source times to UTC when
-- loading or when exposing views. Two tables use composite keys:
-- actual_generation_per_generation_unit (timestamp, point_id) and
-- ipto_week_ahead_load_forecast (timestamp, target_timestamp). Derived from the
-- digital-twin-db init.sql (the Dagster ingestion pipeline for ENTSO-E, IPTO,
-- and Open-Meteo data), with three additions the backend needs:
--   - ipto_unit_production: the backend model name for the unit production
--     table (the ingestion pipeline creates it under a longer historical name)
--   - day_ahead_total_load_forecast: written by the backend forecasting job
--   - n1_day_ahead_classification: written by the backend N-1 classification job
--
-- Apply to your measurement database before starting the stack:
--   psql -h YOUR_DB_HOST -U YOUR_DB_USER -d YOUR_DB_NAME -f data/schema.sql

-- ENTSO-E tables
CREATE TABLE IF NOT EXISTS total_load_actual (
  timestamp TIMESTAMP PRIMARY KEY,
  actual_load NUMERIC
);

CREATE TABLE IF NOT EXISTS total_load_day_ahead (
  timestamp TIMESTAMP PRIMARY KEY,
  total_load NUMERIC
);

CREATE TABLE IF NOT EXISTS total_load_week_ahead (
  timestamp TIMESTAMP PRIMARY KEY,
  min_total_load NUMERIC,
  max_total_load NUMERIC
);

CREATE TABLE IF NOT EXISTS total_load_month_ahead (
  timestamp TIMESTAMP PRIMARY KEY,
  min_total_load NUMERIC,
  max_total_load NUMERIC
);

CREATE TABLE IF NOT EXISTS total_load_year_ahead (
  timestamp TIMESTAMP PRIMARY KEY,
  min_total_load NUMERIC,
  max_total_load NUMERIC
);

CREATE TABLE IF NOT EXISTS generation_forecast_day_ahead (
  timestamp TIMESTAMP PRIMARY KEY,
  scheduled_generation NUMERIC
);

CREATE TABLE IF NOT EXISTS generation_forecast_windsolar (
  timestamp TIMESTAMP PRIMARY KEY,
  solar_dayahead NUMERIC,
  solar_intraday NUMERIC,
  wind_dayahead NUMERIC,
  wind_intraday NUMERIC
);

CREATE TABLE IF NOT EXISTS actual_generation_per_type (
  timestamp TIMESTAMP PRIMARY KEY,
  biomass NUMERIC,
  fossil_brown_coal_lignite NUMERIC,
  fossil_gas NUMERIC,
  fossil_oil NUMERIC,
  hydro_pumped_storage NUMERIC,
  hydro_run_of_river_and_poundage NUMERIC,
  hydro_water_reservoir NUMERIC,
  other_renewable NUMERIC,
  solar NUMERIC,
  wind_onshore NUMERIC,
  energy_storage NUMERIC
);

CREATE TABLE IF NOT EXISTS day_ahead_prices (
  timestamp TIMESTAMP PRIMARY KEY,
  price NUMERIC
);

CREATE TABLE IF NOT EXISTS crossborder_flows (
  timestamp TIMESTAMP PRIMARY KEY,
  gr_al NUMERIC,
  al_gr NUMERIC,
  gr_bg NUMERIC,
  bg_gr NUMERIC,
  gr_it NUMERIC,
  it_gr NUMERIC,
  gr_mk NUMERIC,
  mk_gr NUMERIC,
  gr_tr NUMERIC,
  tr_gr NUMERIC
);

CREATE TABLE IF NOT EXISTS hydro_reservoir_storage (
  timestamp TIMESTAMP PRIMARY KEY,
  stored_energy NUMERIC
);

CREATE TABLE IF NOT EXISTS actual_generation_per_generation_unit (
  timestamp TIMESTAMP,
  point_id TEXT,
  value NUMERIC,
  PRIMARY KEY (timestamp, point_id)
);

-- IPTO tables
CREATE TABLE IF NOT EXISTS ipto_1day_ahead_load_forecast (
  timestamp TIMESTAMP PRIMARY KEY,
  load_forecast NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_2day_ahead_load_forecast (
  timestamp TIMESTAMP PRIMARY KEY,
  load_forecast NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_3intraday_load_forecast (
  timestamp TIMESTAMP PRIMARY KEY,
  load_forecast NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_1day_ahead_res_forecast (
  timestamp TIMESTAMP PRIMARY KEY,
  res_forecast NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_2day_ahead_res_forecast (
  timestamp TIMESTAMP PRIMARY KEY,
  res_forecast NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_3intraday_res_forecast (
  timestamp TIMESTAMP PRIMARY KEY,
  res_forecast NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_week_ahead_load_forecast (
  timestamp TIMESTAMP,
  target_timestamp TIMESTAMP,
  load_forecast NUMERIC,
  PRIMARY KEY (timestamp, target_timestamp)
);

CREATE TABLE IF NOT EXISTS ipto_net_interconnection_flows (
  timestamp TIMESTAMP PRIMARY KEY,
  albania NUMERIC,
  fyrom NUMERIC,
  bulgaria NUMERIC,
  turkey NUMERIC,
  italy NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_res_injections (
  timestamp TIMESTAMP PRIMARY KEY,
  res_injections NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_unit_production_and_system_facts (
  timestamp TIMESTAMP PRIMARY KEY,
  point_id TEXT,
  value NUMERIC
);

CREATE TABLE IF NOT EXISTS ipto_daily_energy_balance (
  timestamp TIMESTAMP PRIMARY KEY,
  lignite NUMERIC,
  natural_gas NUMERIC,
  hydroelectric NUMERIC,
  renewables NUMERIC,
  net_imports NUMERIC
);

-- Open-Meteo table
CREATE TABLE IF NOT EXISTS openmeteo (
  timestamp TIMESTAMP PRIMARY KEY,
  temperature_2m_avg NUMERIC,
  windspeed_10m_avg NUMERIC,
  relativehumidity_2m_avg NUMERIC,
  direct_radiation_avg NUMERIC,
  diffuse_radiation_avg NUMERIC
);
