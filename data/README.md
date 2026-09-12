# data/

Reference files of the bundled system and the data contracts an adopter fills
with their own network and measurements.

## Measurement schema and database ownership

`schema.sql` defines the reference measurement interfaces for the `default`
database, which you provide and fill. For most series a `timestamp`
identifies a row and variables are numeric columns; generation-unit
measurements are keyed by `(timestamp, point_id)`. Normalize timestamps to UTC
before writing; the columns record no source offset. Duplicate timestamps at
the primary key are rejected by the database; repeated instants can still
occur in views or in adapted schemas and are reported by the analytics.

The application database (`backend_db`) is created by Django migrations and
owns users, sessions, audit records, notifications, generated forecasts and
classifications and the approval cache. Generated forecast/classification
tables are created by the committed `card_feed` migrations on `backend_db`,
not by this measurement schema.

## Data dictionary: tables the benchmark and the simulation read

| Table | Variables | Unit | Cadence |
|---|---|---|---|
| day_ahead_prices | price | EUR/MWh | hourly |
| total_load_actual | actual_load | MW | hourly |
| total_load_day_ahead | total_load | MW | hourly |
| generation_forecast_day_ahead | scheduled_generation | MW | hourly |
| generation_forecast_windsolar | solar_dayahead, solar_intraday, wind_dayahead, wind_intraday | MW | hourly |
| hydro_reservoir_storage | stored_energy | MWh | hourly |
| ipto_1day_ahead_res_forecast | res_forecast | MW | hourly |
| actual_generation_per_type | fossil_brown_coal_lignite, fossil_gas, fossil_oil, hydro_pumped_storage, hydro_water_reservoir, solar, wind_onshore | MW | hourly |

The functional benchmark categories reference the eight days after the suite's
anchor in these tables, and the snapshot and contingency simulations read
`total_load_actual` and `actual_generation_per_type` at the requested hour.
The canonical unit of every variable is declared in
`data_analytics/views.py` (`unit_by_variable`); add your variables there. Set
`EXPECTED_STEP_SECONDS` to your cadence.

Loading your own data: apply `schema.sql`, insert your series with UTC
timestamps into these tables (any client; there is no bundled loader), and
verify coverage of the window you will benchmark. To use your own table or
variable names instead, adapt the unmanaged models in
`data_analytics/models.py` and the retrieval mapping, then adapt `TIMESERIES_TARGETS`, `HUMAN` and `VAR_HUMAN` in
`benchmark/generate_suite.py`.

## Provenance of the paper's data

The measurements used in the paper were collected from the ENTSO-E
Transparency Platform, the Greek transmission operator IPTO and the Open-Meteo
API into the authors' operational database. No measurement snapshot and no
ingestion or transformation pipeline is included, and source names alone do
not recreate the processed series. Reproducing the paper's reported numbers
requires that data window, the model and network versions, the experiment
configuration and the saved observations; this repository supports running
the same protocol on your own data instead.

## Network files

- `digital_twin_ext_grid.json`: pandapower model of the studied 35-bus,
  46-line system. Its `sgen.type` column holds pandapower connection types
  (`wye`); energy-source categories are assigned by
  `scenario_simulation/utils.py` into `energy_category` from element names or
  supplied explicitly.
- `buses.csv`, `lines.csv`: metadata read by the topology adapter (`name`,
  `v_nom`, `symbol`, `x`, `y` for buses; `name`, `bus0`, `bus1`, `v_nom`,
  `length`, `carrier` for lines), keyed by element name.

For your own network, supply the same three files and the `energy_category`
column, and replace the reference load and generation allocation rules with
participation factors that represent your system (root README, section 3).

## Predictive models

Both models were trained on the bundled network and the authors' data. They
are not the orchestration language model, and another language model does
not adapt them. Provide compatible models for your system or disable the two
trigger tools (root README, section 8). No training code or data ships here.

- `multi_output_xgb_pipeline.joblib`, day-ahead total load forecast (XGBoost
  multi-output pipeline, `LOAD_FORECAST_MODEL_PATH`). Input: one row with 24
  hourly lags of six variables (`temperature_2m_avg`, `windspeed_10m_avg`,
  `relativehumidity_2m_avg`, `direct_radiation_avg`, `diffuse_radiation_avg`,
  `actual_load`), built in `card_feed/utils.py` from the preceding history;
  output: 24 hourly MW values for the next day.
- `random_forest_model.pkl`, day-ahead N-1 security classification (random
  forest, `SECURITY_MODEL_PATH`). Input: element active-power features named
  `load_<id>_p_mw`, `gen_<id>_p_mw`, `sgen_<id>_p_mw` built from day-ahead
  load and generation totals mapped onto the selected network; output: a
  security label per hour, learned offline from an exhaustive N-1 line-outage
  screening of the bundled network. The runtime contingency tool simulates
  selected outages on request; the exhaustive screening is offline.

Inference-library pins are in `requirements.txt`; the release does not supply
a separate validated training-environment record or a retraining pipeline.
Load predictive binaries only from a trusted source. Record their file hashes,
feature mapping and applicability to your network before interpreting outputs.
The repository license covers the software; the terms of the public data
sources apply to their data.

## Inputs beyond the functional measurement window

The forecasting jobs have prerequisites beyond the functional window.
The load-forecast job reads weather averages and actual-load history; its
runtime implementation uses current UTC time rather than the benchmark's
historical anchor. Security classification reads day-ahead load/generation
and the configured model's expected element features. Review those queries in
`card_feed/utils.py` when choosing a historical-only evaluation subset.

Notification tasks require records in the application database, including any
identifiers requested by your task file. A schema with no rows is not a valid
notification benchmark. No data ingestion service, measurement loader,
synthetic series or example operational account is shipped in this release.
