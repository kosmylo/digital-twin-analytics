# digital-twin-analytics

A governance-aware orchestration framework for transmission-system analytics,
together with the benchmark and evaluation protocol of the paper "A
Governance-Aware Large Language Model Orchestrated Agentic Digital Twin for
Transmission System Operator Control Room Decision Support".
The language model proposes structured tool calls; the backend validates and
dispatches them, bounds the orchestration loop, requests explicit approval for
side-effect actions, renders every quantity of the Results block from backend
output with its provenance, and keeps a persistent audit trail.

To use it, connect three things through the documented interfaces: a
compatible pandapower network with its metadata, time-series data loaded into
the reference measurement schema, and an Ollama-compatible model-serving
endpoint. The benchmark then runs on your deployment and produces the metric
families and result summaries the paper reports, measured on your network,
your data and your models under the same protocol. The backend exposes the
session, history and audit APIs that a dashboard integrates with.

Contents

1. Architecture and included capabilities
2. Installation and configuration
3. Connect a network model
4. Connect time-series data
5. Connect a language model
6. Authentication and API usage
7. Add or disable a tool
8. Optional forecasting and security models
9. Run the benchmark on your deployment
10. Paper-to-code map, scope and limitations
11. License and citation

## 1. Architecture and included capabilities

- `agent_gateway/`: the gateway (`/api/agent/`), the governance layer
  (structured action contract, tool whitelist, argument validation, step
  budget, action-specific single-use approval tokens, shared execution
  boundary, audit records with phases), deterministic analytics
  (`analytics.py`), the shared quantity semantics (`quantities.py`), the
  optional request-to-call consistency check (`consistency.py`), and the
  output boundary that renders typed facts (`[F2]`, `[P1]`) into values with
  units, instants and a data-quality line.
- `scenario_simulation/`: topology, hourly snapshot power flow and selected
  line-outage contingency simulation on pandapower, with the reference
  measurement-to-element mapping adapters (`utils.py`).
- `data_analytics/`: measurement retrieval with a canonical unit per variable,
  and the table catalog.
- `card_feed/`: notifications produced by simulations, and the optional
  forecasting and security-classification jobs.
- `authentication/`, `routers/`: JWT authentication with Operator and Developer
  roles; ownership of the two databases.
- `benchmark/`, `evaluation/`: the 118-task core suite and its 64-task
  extension with their seeded generator, the harness, the scorer, statistics,
  baselines, ablations, probes, physical and predictive-model checks, and table
  generation (section 9).

## 2. Installation and configuration

Primary procedure: Docker Compose. Prerequisites: Docker with Compose, a
PostgreSQL or TimescaleDB instance holding your measurements, an
Ollama-compatible endpoint. The image is built from `Dockerfile` (Python
3.10, Django 5.2 LTS, Django REST Framework 3.16; `requirements.txt`).
Runtime dependencies are pinned in `requirements.txt`.

Two databases with distinct responsibilities:

| Alias | Owner | Contents |
|---|---|---|
| `default` | you | the measurement tables of `data/schema.sql` |
| `backend_db` | the application (migrations) | users, sessions, audit records, notifications, generated forecasts and classifications, the shared approval cache table |

1. `cp .env.example .env`. Set the secret key and allowed hosts, both database
   blocks (`DB_*` for the measurements, `BACKEND_DB_*` for the application;
   in the supplied Compose layout the application database is reachable at
   `backend_db:5432`), `OLLAMA_URL`, `MODEL_NAME`, `ALLOWED_MODELS`,
   `EXPECTED_STEP_SECONDS` (the sampling cadence of your measurements, in
   seconds) and the `NETWORK_*` paths.
2. Apply `data/schema.sql` to the measurement database and load your data
   (section 4).
3. `docker compose up -d --build`. The entrypoint waits for both databases, migrates
   `default` and `backend_db`, and creates the cache table on `backend_db`.
   The application listens on port 5005 inside the container and 8000 on the
   host; internal tool calls use `INTERNAL_API_BASE` (port 5005).
4. Provision an operator account (registration is administrator-controlled):
   `docker compose exec django_app python manage.py shell -c "from django.contrib.auth import get_user_model; from getpass import getpass; get_user_model().objects.create_user(username='op', password=getpass('Operator password: '), role='Operator')"`
5. Authenticate at `POST /api/auth/login/` and send `Authorization: Bearer
   <access>` with every request (section 6).

All `NETWORK_*` and predictive-model paths must be readable by the application
process; relative resource paths resolve from the project root, mounted at
`/code`. Configure container-reachable database/model hosts, not the host's
loopback address. Keep the Compose database credentials and the `BACKEND_DB_*`
values consistent. The supplied credentials are local-development examples.

For native use, install `requirements.txt` in the intended Python environment,
provide both databases, and run these commands from the repository root:

```sh
python manage.py migrate --noinput --database=default
python manage.py migrate --noinput --database=backend_db
python manage.py createcachetable --database=backend_db
gunicorn --config gunicorn-cfg.py core.wsgi
```

Then provision/login the user as above, without the Docker prefix. Native
hosts/ports must be changed from container service names to reachable values;
the supplied Gunicorn configuration listens on 5005, whereas Compose exposes
8000 on the host. The main application uses `python-decouple` to read `.env`;
standalone evaluation clients receive explicit CLI/matrix values and do not
inherit application configuration automatically. Evaluation-only URL switches
also have an environment-variable fallback, so pass those switches through
the process environment if the Django URL configuration is not initialized.

Keep secrets out of version control and published run records. Use deployment-
appropriate DEBUG, hosts, database credentials and network access controls.
A standalone scheduled-job process is optional, is not started by the default
Gunicorn command, and must be configured separately if required.

## 3. Connect a network model

`NETWORK_MODEL_PATH` accepts a pandapower JSON file. The topology adapter also
reads `NETWORK_BUSES_CSV` and `NETWORK_LINES_CSV` at start-up: one row per
bus with at least `name`, `v_nom`, `symbol`, `x`, `y`, and one row per line
with at least `name`, `bus0`, `bus1`, `v_nom`, `length`, `carrier`, matching
the element names of the pandapower model. Coordinates are joined to buses by
identity. The bundled `data/digital_twin_ext_grid.json` (35 buses, 46 line elements: 45 transmission lines and the connection to the external grid)
and its CSV files are reference assets. A valid operating point still
requires compatible measurements and explicit handling of unmapped categories.

A network file defines topology and element parameters, not an operating
point. The reference adapter (`scenario_simulation/utils.py`) builds the
operating point of a requested hour from measured totals:

- Load: `total_load_actual` is allocated equally across the network's load
  elements; reactive powers stay at their template values.
- Generation: the seven categories of `actual_generation_per_type` (`solar`,
  `wind_onshore`, `fossil_brown_coal_lignite`, `fossil_gas`, `fossil_oil`,
  `hydro_pumped_storage`, `hydro_water_reservoir`) are allocated equally
  within each category across the eligible elements of `gen` and `sgen`
  together, so every total is conserved once. Elements are assigned to a
  category through the `energy_category` column of `gen` and `sgen`; set it
  explicitly for your network, or leave it empty and the adapter classifies
  elements from their names. Existing `type` metadata (for example `wye` or
  `delta` on static generators) is preserved, not interpreted as an energy
  category. A measured
  zero assigns zero; categories without eligible elements and elements of
  unknown category are reported in the simulation result (`mapping_report`)
  and in the operator's data-quality line.

Replace the equal allocations with participation factors for your own system;
the adapter functions are the extension point and their contract is the one
above. The bundled forecasting and security models are specific to the bundled
network (section 8).

## 4. Connect time-series data

`data/schema.sql` defines the reference measurement interfaces: for most
series a `timestamp` identifies a row and variables are numeric columns; unit
measurements are keyed by `(timestamp, point_id)`. Normalize timestamps to
UTC before writing; the `TIMESTAMP` columns record no source offset. Load your
data into these tables, or adapt the unmanaged models of
`data_analytics/models.py` and the retrieval mapping to your own names.

The retrieval endpoint returns, for every variable, a canonical `unit` next to
the display label (`data_analytics/views.py`, `unit_by_variable`). Add your
variables to that table; the governance layer renders and the evaluator
verifies with that unit, never with the label. `data/README.md` lists the
tables and variables the benchmark and the simulation read, with their units
and cadence.

`EXPECTED_STEP_SECONDS` declares the sampling cadence used to compute coverage
of a requested interval. Rows outside the requested window are excluded and
reported; repeated timestamps and non-finite values are reported; with at most
one usable point, or coverage below `INCOMPLETE_COVERAGE_THRESHOLD` (default
0.5), the deterministic incomplete-data diagnostic replaces the answer, and an
extremum reported under a coverage warning is the extremum of the available
samples. `evaluation/coverage_threshold_sensitivity.py` measures how the
delivered statistics degrade with coverage on your data.

Generated forecasts and classifications are owned by `backend_db` and created
by the committed application migrations. They are not defined in the external
measurement schema.

## 5. Connect a language model

Run the model server separately. Set `OLLAMA_URL`, `MODEL_NAME` and
`ALLOWED_MODELS` (the default model must be in the allowed list),
`LLM_TEMPERATURE` and `OLLAMA_TIMEOUT`. The adapter
(`agent_gateway/views.py::_call_ollama_generate`) calls Ollama's
`/api/generate` with the model, the assembled prompt and the temperature. Any
endpoint that implements that route can be used; another serving protocol
needs an adapter in that function.

The model must return the structured actions defined in `agent_gateway/llm.py`
(a JSON object with `type` `tool_call` or `final`) and refer to quantities in
final answers by fact identifiers, never by literal numbers; answers that
break the contract are withheld by the output boundary and replaced by the
deterministic fallback. The Python template is authoritative; `prompts/`
holds readable exports. Record the model artifact, quantization, context and
decoding settings of any experiment: a model name alone does not identify a
configuration.

## 6. Authentication and API usage

`POST /api/auth/login/` accepts a JSON username/password pair and returns
access and refresh tokens. Protected analytical/session endpoints require an
authenticated account; forecasting job endpoints additionally require the
Operator or Developer role. Login and token-renewal endpoints are the necessary
exceptions to an authentication requirement. Registration requires an
administrator unless `ALLOW_PUBLIC_REGISTRATION=1` is explicitly enabled for
an isolated installation. Do not enable public self-enrollment on a shared
operator service without an appropriate authorization policy.

| Endpoint | Purpose |
|---|---|
| `POST /api/agent/new_chat/` | new session |
| `POST /api/agent/chat/` `{"message", "model", "session_id" or "new_session"}` | one governed turn |
| `POST /api/agent/approve/` `{"approval_token"}` | execute a gated proposal once |
| `GET /api/agent/audit/?session_id=` | action records with phases and execution envelopes |
| `GET /api/agent/history/`, `/sessions/`, `/tools/` | conversation state; tool metadata (full argument definitions are in `prompts/tool_schemas.json`) |

A completed chat response contains `answer`, `trace`, `model_used` and
`session_id` with `trace.final = true`. A model-authored answer may contain
commentary followed by a deterministically rendered Results block and Source
line. Deterministic diagnostic and fallback responses each follow their own
documented terminal path. A gated proposal instead contains `requires_approval = true`,
`approval_token`, `tool`, `arguments` and `side_effects`; the token is bound to
the user, tool and arguments, expires after `APPROVAL_TTL_S` and is consumed
once.

With `REQUEST_CHECK_MODE` set to `flag`, `enforce` or `clarify`, every validated
call is also compared with the dates, hours, counts, line indices and sources
the request states (`agent_gateway/consistency.py`): `flag` runs the call and
reports the mismatch in the answer and the audit record, `enforce` rejects it
before dispatch with the mismatch as the reason, and `clarify` asks the operator.
The default, `off`, keeps the behavior without the check. The audit endpoint returns the complete raw result of every execution
up to 2,000,000 serialized characters; larger results keep their digest, size,
summary and a leading excerpt.

## 7. Add or disable a tool

A tool needs a `ToolSpec` in `agent_gateway/tools.py` (method, argument
serializer, `side_effects`, `auto_run`, `whitelisted`, `fixed_params`), an
argument serializer in `agent_gateway/serializers.py`, a backend endpoint that
takes its arguments in the JSON body for POST tools, and a result shape that
`agent_gateway/analytics.py` summarizes; a new result family also needs typed
facts in `quantities.summary_facts` and a deterministic fallback.
`whitelisted=False` prevents dispatch by the agent; it does not remove the
backend route or a scheduled job, which are disabled separately. After a
registry change, regenerate the exports:
`docker compose exec django_app python scripts/export_tool_schemas.py`.

## 8. Optional forecasting and security models

`data/multi_output_xgb_pipeline.joblib` (day-ahead total load) and
`data/random_forest_model.pkl` (day-ahead N-1 security classification) were
trained on the bundled network and the authors' data; their input contracts
are described in `data/README.md`. They are independent of the orchestration
model. For your own system, provide
compatible models at `LOAD_FORECAST_MODEL_PATH` and `SECURITY_MODEL_PATH`, or
set `whitelisted=False` on the two trigger tools, re-export the schemas and
leave the jobs off. Both models come from the authors' earlier work on
day-ahead load forecasting and grid security assessment. The trigger endpoints
report whether the job produced its output (200, or 422 with
`produced: false`); `FORECAST_JOB_DAY` pins the job day for an evaluation on a
historical window.

## 9. Run the benchmark on your deployment

The benchmark and the evaluation toolkit are optional to execute (retain their
shared modules in the repository). They provide measurements on your deployment
for the evaluation families described by the manuscript:
governance invariants, task outcomes, cross-model invariance, baselines
(B1, B1-P, B2 and B2 with plans), ablations, sensitivity to temperature, step
budget and whitelist size, the request-to-call check, adversarial containment,
authorization and token-lifetime probes, whitelist enforcement, the physical
validity of the power flow services, the completeness threshold, and latency
under concurrency. In outline:

1. Dedicate an instance to evaluation. Apply the baseline server settings and
   entry-specific overrides shown by the matrix, including fixtures and any
   required baseline/ablation switches. Keep these switches disabled on a
   normal operator deployment.
2. Load the measurement snapshot into the evaluation database and seed the
   notifications (`scripts/snapshot.py`, `data/README.md`). The snapshot of the
   paper is archived on Zenodo (https://doi.org/10.5281/zenodo.24013237): unzip
   it into `data/`. Generate and
   validate the task suite for your window, network, line indices and absent
   dates (`benchmark/README.md`; `--suite-version v3` adds the extension to the
   core suite).
3. Copy `evaluation/configs/run_matrix.yaml` to a private `*_local.yaml`
   profile; set the suite, models, result path and endpoint there. Supply
   credentials through `EVAL_USERNAME`/`EVAL_PASSWORD` or that private file.
   Review `python evaluation/run_matrix.py --matrix <profile> --dry-run`.
4. Execute one compatible server-setting group at a time with `--only`.
   The runner displays the settings each group needs: apply them to the
   evaluation instance, restart it, and acknowledge them with
   `--assume-server-configured`. Offline scoring needs no acknowledgment.
   Run `--phase tables` once its metrics files exist (`evaluation/README.md`).

`benchmark/README.md` explains what each category measures and what to adapt
for another network; `evaluation/README.md` explains the protocol, the
metrics, their correspondence to the paper's tables, and the reporting policy.

## 10. Paper-to-code map, scope and limitations

| Requirement in the paper | Entry points | Boundary |
|---|---|---|
| R1 numerical provenance and audit | `agent_gateway/analytics.py`, `quantities.py`, `views.py::_emit_grounded_final`, `_dispatch_and_record`, audit models and `/api/agent/audit/` | provenance and deterministic rendering certify the source of every number, task correctness is scored separately, and the power flow services are validated by the offline analyses; the scorer counts computed results and echoed request parameters separately |
| R2 controlled tools | `llm.parse_json_action`, `tools.py`, `serializers.py`, dispatch validation, optional `consistency.py` | tool and backend contracts must agree; `prompts/tool_schemas.json` is exported from the source; the request check uses explicit statements and a controlled source vocabulary only |
| R3 bounded execution | chat loop, `MAX_AGENT_STEPS`, repeated-call handling, trace | the step budget bounds model calls and attempted actions, and the model and tool timeouts bound wall-clock time |
| R4 approval | gate, `/api/agent/approve/`, cache-backed single-use tokens, phase and binding records | backend routes addressed outside the agent keep their own authorization |
| R5 anomalies | series checks, declared cadence, requested-window filtering, transport errors, deterministic fallbacks | coverage checks apply to the returned rows |
| R6 sessions and traceability | session, history and audit endpoints, authentication | backend APIs for dashboard integration |
| R7 reasoning and computation separated | Ollama interface, registry transport, deterministic backends | adapters and predictive models are validated per system |

Scope: the properties reported are those the benchmark measures under its
stated conditions. The interfaces above support reuse of the architecture on
any compatible network, data source and model; the paper's own results
correspond to the authors' measurement window and models (`data/README.md`).

## 11. License and citation

The software is released under the Apache License 2.0 (`LICENSE`, `NOTICE`).
Each table of the measurement snapshot remains under the terms of its source
(`data/README.md`). The benchmark suite and the evaluation records are under
CC BY 4.0, and the snapshot and the records of the reported campaign are archived
on Zenodo (https://doi.org/10.5281/zenodo.24013237). Cite the work with `CITATION.cff`.
Released changes are listed in `CHANGELOG.md`.
