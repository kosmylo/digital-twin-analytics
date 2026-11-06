# data/

Reference files of the bundled system and the data contracts an adopter fills
with their own network and measurements.

## Measurement schema and database ownership

`schema.sql` defines the reference measurement interfaces for the `default`
database, which you provide and fill. Its table definitions are those of the
ingestion project that fills the paper's database (its `init.sql`), so a
snapshot of that database loads into a database created from this file. For most series a `timestamp`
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
| day_ahead_prices | price | EUR/MWh | hourly, quarter-hourly from October 2025 |
| total_load_actual | actual_load | MW | hourly, quarter-hourly from November 2025 |
| total_load_day_ahead | total_load | MW | hourly, quarter-hourly from November 2025 |
| generation_forecast_day_ahead | scheduled_generation | MW | hourly, quarter-hourly from October 2025 |
| generation_forecast_windsolar | solar_dayahead, solar_intraday, wind_dayahead, wind_intraday | MW | hourly, quarter-hourly from October 2025 |
| hydro_reservoir_storage | stored_energy | MWh | weekly |
| ipto_1day_ahead_res_forecast | res_forecast | MW | half-hourly, quarter-hourly from October 2025 |
| actual_generation_per_type | biomass, fossil_brown_coal_lignite, fossil_gas, fossil_oil, hydro_pumped_storage, hydro_run_of_river_and_poundage, hydro_water_reservoir, other_renewable, solar, wind_onshore, energy_storage | MW | hourly |

The cadences are those of the paper's database, which stores each series at
the market time unit of its source. Where a value of an hour is meant (the
operating point of the snapshot and contingency simulations, the history of the
load forecast and the day-ahead totals of the N-1 classifier), the hourly mean
over the hour is read (`data_analytics/hourly.py`), which for an hourly series
is its single sample. Coverage of a retrieval is judged against
`EXPECTED_STEP_SECONDS` (hourly) or the per-table setting
(`ipto_1day_ahead_res_forecast=1800` for this database), the coarsest interval
of each series.
The reservoir storage is published weekly, so it cannot be judged on the daily
windows of the time-series tasks; the shipped suites are generated without it
(`benchmark/README.md`). The ingestion adds a column to
`actual_generation_per_type` whenever the source reports a new production type.
In the paper's period, biomass, run-of-river hydro, other renewables and energy
storage are never filled for Greece, so the seven categories the reference
adapter maps carry all the reported generation.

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
API into the authors' operational database by an ingestion pipeline maintained
separately. The evaluation reads them from a frozen snapshot of that database,
described next, so every run reads identical inputs.

## Measurement snapshot

`scripts/snapshot.py` freezes a period of the measurement database into files
and loads them into another database:

- `export` writes the tables the evaluation reads (`--all-tables`: every
  measurement table of `schema.sql`) for a period as one gzipped CSV per table
  and month (`data/snapshot/measurements/<table>/<YYYY-MM>.csv.gz`), with
  `data/snapshot/MANIFEST.json`: per table the rows, first and last timestamp,
  sampling interval overall and per month, missing intervals and null counts,
  the source and a licence note, and the SHA-256 of every file's content. With
  `--notifications` it also writes the simulation notifications of the
  application database, which the notification tasks read. It suggests
  `EXPECTED_STEP_SECONDS_BY_TABLE` from the coarsest interval of each table
  (a finer setting would call the coarser months incomplete), lists the tables
  coarser than daily, and the tables whose interval changes within the period.
- `load` creates the tables of `schema.sql` in a target database (with
  `--create-db`, the database itself), checks every file against the manifest,
  loads it and verifies the result; loading again replaces the same months.
- `verify` re-exports every file from a database and compares checksums.
- `notifications` adds the simulation notifications of an application database
  to an existing snapshot, for when the measurement database and the
  application run on different machines.
- `check-suite` checks, from the files alone, that the snapshot holds every
  input a task suite reads: the series and day of each retrieval (and none on
  the no-data days), the load and the mapped generation of each simulated hour,
  the notifications the notification tasks ask for, and the forecasting jobs'
  inputs on the job day.

`load` adds, as numeric, any column a snapshot table has and `schema.sql`
lacks, since the ingestion adds generation columns over time.

A fresh evaluation instance has no application data. Its notifications are
created by `scripts/make_notifications.py`, which runs the day-ahead load
forecast and N-1 classification jobs (and, with `--simulation-hour`, the
operator's snapshot power flow) on the loaded snapshot for a period of days;
each job and each violation writes its notification as in operation. The
`notifications` step then adds them to the snapshot.
- `seed-backend` replaces the notifications of an evaluation instance with the
  snapshot's, keeping their identifiers; run it before each campaign entry,
  since approved contingency simulations add notifications.

The snapshot needs no TimescaleDB: any PostgreSQL database works, for example a
new database in the compose Postgres, to which the evaluation instance points
`DB_HOST` and `DB_NAME`. A table coarser than daily cannot be judged on the
daily windows of the time-series tasks: generate the suite without it
(`benchmark/generate_suite.py --exclude-target table:variable`). Publish a
table only where its source terms allow. The released snapshot holds all ten
tables, each under the terms of its source as recorded in its manifest. Where
an adopter's sources restrict redistribution, `python scripts/snapshot.py
withhold` removes the files of the tables listed in `WITHHELD` and keeps their
row counts and checksums, and `load` and `verify` skip them.

## Network files

- `digital_twin_ext_grid.json`: pandapower model of the studied 35-bus system,
  with 46 line elements, 45 transmission lines and the connection to the
  external grid. Its `sgen.type` column holds pandapower connection types
  (`wye`); energy-source categories are assigned by
  `scenario_simulation/utils.py` into `energy_category` from element names or
  supplied explicitly.
- `buses.csv`, `lines.csv`: metadata read by the topology adapter (`name`,
  `v_nom`, `symbol`, `x`, `y` for buses; `name`, `bus0`, `bus1`, `v_nom`,
  `length`, `carrier` for lines), keyed by element name.

Properties of the bundled network, as `evaluation/powerflow_validation.py
network-report` lists them: every bus at 380 kV, no transformers, 45 lines of
one standard type (`Al/St 240/40 4-bundle 380.0`, rating 2 kA) plus the line to
the slack bus, which is one external grid; per-bus voltage limits 0.95 to 1.05
per unit; template dispatch zero for every load and generator, and no rated
power stored for the generators. Generator categories without a measured
counterpart (nuclear, biomass, geothermal) stay at the template dispatch, and
the measured `hydro_pumped_storage` has no element and is reported as unmapped.
`powerflow_validation.py` also measures the sensitivity of the snapshot to the
nodal allocation, cross-checks the power flow with PYPOWER, and compares the
slack injection and losses with measured interconnection flows.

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
  forest, `SECURITY_MODEL_PATH`), from the authors' earlier work on grid security
  assessment. Input: element active-power features named `load_<id>_p_mw`,
  `gen_<id>_p_mw`, `sgen_<id>_p_mw`, built from day-ahead load and generation
  totals mapped onto the selected network; output: a security label per hour,
  learned offline from an exhaustive N-1 screening of line and generator outages
  of the bundled network. The runtime contingency tool simulates selected
  outages on request; the exhaustive screening is offline.

Both files are serialized with the pinned inference libraries
(`requirements.txt`): the classifier, trained with scikit-learn 1.5.1, was
re-saved with the pinned scikit-learn 1.3.2, and the forecasting pipeline with
the pinned XGBoost 3.1.2. On 5,000 inputs the re-saved classifier gives the same
class probabilities as the original under scikit-learn 1.5.1, and the re-saved
pipeline the same forecasts as before, so loading them raises no version
warning and changes no result.

The release covers inference: `requirements.txt` pins the inference libraries,
and the training of both models belongs to the authors' earlier work.
Load predictive binaries only from a trusted source. Record their file hashes,
feature mapping and applicability to your network before interpreting outputs.
The software is licensed under the Apache License 2.0. Each table of the
measurement snapshot remains under the terms of its source: the ENTSO-E data,
including the day-ahead prices of the Hellenic Energy Exchange, under the
ENTSO-E Transparency Platform terms of use, IPTO's forecast under IPTO's terms
of use, and the Open-Meteo weather data under CC BY 4.0. The benchmark suite and the
evaluation records are under CC BY 4.0.

## Inputs beyond the functional measurement window

The forecasting jobs have prerequisites beyond the functional window.
The load-forecast job reads weather averages and actual-load history; its
runtime implementation uses current UTC time rather than the benchmark's
historical anchor. Security classification reads day-ahead load/generation
and the configured model's expected element features. Review those queries in
`card_feed/utils.py` when choosing a historical-only evaluation subset.

Notification tasks require records in the application database: the
snapshot's notifications, loaded with `scripts/snapshot.py seed-backend`, are
that seed. A schema with no rows is not a valid notification benchmark.
