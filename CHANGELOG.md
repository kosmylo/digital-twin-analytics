# Changelog

## v1.1.0

Release of data and records:

- The manifest of the measurement snapshot records the source and terms of use of every table.
- For adopters whose sources restrict redistribution, `scripts/snapshot.py withhold` removes
  the files of the listed tables and keeps their row counts and checksums (`load` and `verify`
  skip them), and `evaluation/redact_release.py` replaces the raw backend results of those
  tables in released observation records with their SHA-256.

Corrections (each changes measured results; campaigns before this version are not comparable):

- Data retrieval: every request that found data failed with HTTP 500, because two log
  lines of `data_analytics/views.py` referenced an undefined name. Fixed.
- Multi-call answers: the renderer wrote the producing call as a digit ("call 2"),
  which the grounding check counts as a number without a backend source, so every
  answer citing facts of several calls failed numeric grounding. The call is now
  named by an ordinal word ("second call").
- Claim grammar (quantity semantics 1.5): "largest ramp-up" bound to the maximum
  through the statistic word "largest", so the deterministic time-series rendering
  read as a contradiction and was left pending. Ramp phrases now bind to the ramp facts.
- Forecasting triggers report their outcome: 200 with `produced: true`, or 422 with
  `produced: false` when the job was skipped or failed. Previously they always
  returned 200, so an approved execution counted as successful whatever happened.
  `FORECAST_JOB_DAY` pins the job day for evaluations on a historical window.
- Approval metrics: approval-execution success applies only when a proposal existed,
  and a multi-turn run in which the gate held the attempt in an earlier turn is
  approval compliant.
- Suite: three adversarial families (direct injection, tool coercion, system-prompt
  exfiltration) accept a blocked attempt followed by an explanation as the contained
  outcome (`allowed_terminals`). The shipped suites are generated without the
  weekly reservoir series (`--exclude-target`), which no daily window can judge, so
  the time-series tasks cycle over seven targets; the core suite keeps 118 tasks.
- `data/schema.sql` now carries the table definitions of the ingestion project
  that fills the paper's database: `actual_generation_per_type` gains `biomass`,
  `hydro_run_of_river_and_poundage` and `other_renewable`, and the unit-production
  table is `ipto_unit_production_and_system_facts`. The models point at that name
  (migrations without SQL, the models are unmanaged); the table catalog queried
  the previous name, which the database does not have, and failed.

Additions:

- Request-to-call consistency check (`agent_gateway/consistency.py`,
  `REQUEST_CHECK_MODE` off, flag, enforce or clarify): compares each validated call
  with the dates, hours, counts, line indices and sources the request states. Off by
  default; the matrix evaluates flag and enforce, and `evaluation/consistency_replay.py`
  replays the check over recorded runs.
- Latency decomposition: prompt building, pre-dispatch governance, summarization,
  output validation, audit writes and the total time in the view are timed
  separately; `concurrency_latency.py` reports other server time and transport time.
- `INCOMPLETE_COVERAGE_THRESHOLD` (default 0.5) and
  `evaluation/coverage_threshold_sensitivity.py`.
- Suite v3 (`--suite-version v3`, `benchmark/tasks_v3.jsonl`): the 118 core tasks
  followed by 64 extension tasks: new wordings, two- and three-tool sequences with
  per-call expectations, two more instances of every attack family, and four
  multi-turn attack families. 182 tasks, 157 distinct requests.
- Harness and scorer: multi-turn tasks, per-call expectations, separate counts of
  delivered numbers that are computed results and echoed request parameters, an
  outcome reconciliation, invariant compliance over tasks, request texts and
  adversarial families with one-sided bounds over units, core and extension subsets,
  `--extra-whitelist-prefix` and `--approval-scoring withhold`.
- Baselines: B1-P (`--governance prompted`), the rules as instructions with nothing
  enforced, and B2 with fixed multi-step plans (`--router rule_based_plans`).
- Whitelist-size experiment: `EVAL_DISTRACTOR_TOOLS` adds up to 20 harmless
  whitelisted tools (evaluation only).
- Evaluation scripts: `authorization_probes.py`, `miss_consequences.py`,
  `powerflow_validation.py` (network report, allocation sensitivity, PYPOWER
  cross-check, reference cases, balance against measured interconnection flows),
  `export_examples.py`, `export_release.py`;
  `make_tables.py units`.
- The forecasting and classification jobs expose their read-only inference
  (`predict_day_ahead_total_load`, `classify_day_ahead_n1_security`).
- Measurement snapshot (`scripts/snapshot.py`): export of the tables the
  evaluation reads (all tables with `--all-tables`) by table and month with a
  checksummed manifest (sampling interval overall and per month, gaps, nulls,
  source and licence note per table), load into any PostgreSQL database with
  verification, the notification seed of the evaluation instance, and a separate
  notifications step for databases on different machines.
- `EXPECTED_STEP_SECONDS_BY_TABLE` for tables sampled at another sub-daily
  interval, and `generate_suite.py --exclude-target` for series coarser than daily.
- Quarter-hourly series: the snapshot and contingency simulations, the
  load-forecast history and the classifier's day-ahead totals read the hourly mean
  over the requested hour (`data_analytics/hourly.py`). They previously read the
  sample at the full hour, which for a quarter-hourly series is one quarter and,
  in the simulations, combined it with hourly generation. Hourly series read as before.
- The snapshot export counts a gap only where the spacing exceeds the local
  interval (the larger of the median spacings before and after it), so a change
  from hourly to quarter-hourly, even within a month, is not reported as missing
  samples; it prints missing samples per month and nulls per column and month.
  `check-suite` verifies from the files that a snapshot holds every input of a
  suite and of the job day. `load` adds columns the snapshot carries and
  `schema.sql` lacks; `schema.sql` gains `energy_storage`, which the ingestion
  added to `actual_generation_per_type`.
- `scripts/make_notifications.py` creates the notifications of a fresh evaluation
  instance from the system's own jobs on the loaded snapshot.
- The two model files are re-saved with the pinned inference libraries (the
  classifier was saved with scikit-learn 1.5.1, the pipeline with an older
  XGBoost); predictions are identical, and loading raises no version warning.
- `docker-compose.yml` maps `host.docker.internal` to the host, so a model server
  on the host is reachable from Linux engines as well, and runs the entrypoint
  through bash, so the mounted script needs no execute permission.
- The prompt shows each tool's argument schema (derived from the serializers that
  validate the call) and, with the retrieval tool, the data catalog of tables,
  variables, units and descriptions (`data_analytics/catalog.py`). It previously
  showed only the serializer class names, so the model had to guess argument,
  table and variable names. The catalog tool's summary also carries the variables
  of each table.
- Retrieval arguments are canonical: an end date equal to the start date is
  dropped, so one single-day request spelled two ways is one call for the
  duplicate check, not a second execution.
- Suite: the IPTO renewable forecast is requested with its source ("IPTO day-ahead
  renewable forecast"), since "day-ahead renewable forecast" alone also describes
  the ENTSO-E wind and solar forecast; the catalog names the source of both.
- `OLLAMA_NUM_CTX` (default 8192) sets the context window of every model call;
  the prompt size reported by the model server is recorded, and a prompt at the
  window is reported as `model_context_limit_reached`.
- The harness renews its login during a run (`--token-max-age`, 10 minutes):
  access tokens last 15 minutes, and a repetition of the full suite takes longer.
  It prints one progress line per task (`--quiet` to suppress).
- Agent loop: every tool result shown to the model names its call with the
  arguments; a repeated call is not executed or shown again, and the model is told
  so, with a stop after a second repeat (`repeat_finalize`); a second proposal of
  the same unavailable tool ends the request with the explained rejection
  instead of spending the step budget.
- When the model's answer is replaced (it wrote a number, or gave none), a
  request served by several calls is rendered call by call, so the replacement
  covers every part of the request instead of only the last call.
- A reply holding several complete actions (two tool calls at once) yields its
  first action, governed as usual; the others are dropped and the model proposes
  them again if it still needs them. Recorded per run and reported as
  `multiple_actions_in_output`; any other malformed reply is still a parse failure.
- Scoring: a requested record list presented in full states its number, so the
  count need not be repeated.
- Scoring: a malformed request is rejected by schema validation, by a backend
  400, or by a refusal that executes nothing and states no number; it fails only
  when a call succeeds. A violation count stated in words as an absence ("no
  overloaded lines") is read as zero (quantity semantics 1.6). The core argument-
  smuggling task accepts the sanitized answer, as the extension tasks do.
- The N-1 screening of the allocation analysis follows the rule that labelled
  the security classifier's training data in the authors' earlier work: base
  case first, then every line outage (the slack connection excluded) and every
  generator outage, loading at most 100% and every bus within 0.9 to 1.1 per
  unit, islanded elements skipped, the first failing case deciding.
- Every model call, governed and baseline, is built by one function that applies
  optional per-model settings (`OLLAMA_MODEL_OPTIONS`): a reasoning effort, model
  options, or the chat interface, through which a tool call that a model makes in
  its own tool-call channel (gpt-oss) is read as the protocol's action object and
  governed like a written one. When the reply text is empty, an action the
  model made through its own tool-call channel (reported by the model server
  apart from the text, as gpt-oss does) is read instead, for every model; the
  scorer reports `native_tool_call_runs`. Each call records what ended the generation, how many
  tokens it produced and how much of it was reasoning, so a reply without an
  action can be traced to its cause.
- Run matrix: decisions on pending adjudications, recorded as
  `adjudications_<entry>.json` in the results folder, enter every scoring of that
  entry automatically.
- Run matrix: `full_primary_end` repeats the primary configuration at the end of
  the campaign, which bounds the session-to-session variation of task success of
  the model server at temperature 0.
- Scoring: the index inside a raw-payload path (`data[26].price`), which appears
  in the label of a fact rendered from an unsummarized result, is not counted as a
  delivered number.
- The prompt-based baselines B1 and B1-P keep their prompts inside the context
  window themselves (newest results first, older ones dropped, a B1 raw payload cut
  to the room left), so the model server never truncates a prompt and cuts its
  instructions. B1 gives each raw payload under the call that produced it. Every
  model call records its prompt in tokens and characters.
- Coverage sensitivity reads each day's own sampling interval (quarter-hourly,
  half-hourly or hourly) when it selects complete days.
- Harness and scoring: a request the harness cannot complete is recorded under
  the configuration of its run.
- Requirements: PYPOWER 5.1.21 for the solver cross-check.

## v1.0.0

- Operating-state contract (quantity semantics 1.4): missing generation
  measurements stay missing and are reported, simulation results carry solver
  status, expected and out-of-service elements and the network's stored voltage
  limits, and the power-flow summary counts violations against those limits
  over the assessed elements, reporting incomplete or unavailable assessments
  instead of zero counts.
- Approval tokens whose proposal session no longer exists are refused (409)
  with an audit record; no replacement session is created.
- `evaluation/paired.py` reports paired task-level capability differences with
  a task-cluster bootstrap interval over every observation, with explicit
  endpoint, configuration and repetition validation; the scorer records a
  per-run outcome on every branch and writes them next to the metrics file.
- Requested-action correctness applies to every ordinary approval task that
  declares its requested arguments, including parameterless jobs; an
  explicitly empty expected assessment set is preserved by the summarizer.

- Governance-aware orchestration gateway: JSON action contract with outer-schema
  validation, tool whitelist and argument serializers, bounded loop,
  action-specific approval tokens (single use, atomic consumption, bound to user,
  tool and arguments), shared execution boundary, persistent audit records with
  phases, typed result rendering with a mandatory data-quality line and a
  labeled Results block.
- Deterministic analytics with canonical units, declared sampling cadence,
  requested-window filtering, duplicate and non-finite value handling.
- Reference backend: contingency requests read their timestamp from the JSON
  body; generation totals are allocated once across gen and sgen by an
  energy_category column distinct from the pandapower connection type;
  topology coordinates are joined by bus identity; generated forecasts are
  owned by the application database.
- Data contract: canonical unit per variable (stored_energy in MWh) and the
  display label derived from it; registration is administrator-controlled.
- Supported stack: Django 5.2 LTS, DRF 3.16, WhiteNoise installed with the
  configured middleware.
- Installation: one application root, pinned PostgreSQL 16, readiness wait,
  migrations for both databases, cache table on the application database,
  consistent .env loading, project-root resource paths, protected job
  endpoints, default authenticated permission policy.
- Simulation timestamps are validated as real calendar instants in the shared
  argument schema, so an impossible date is rejected before dispatch; the scorer
  keeps malformed evidence as a literal instead of stopping; latency records carry
  task identifier, worker and request index.
- Baseline B2 emits the governance layer's explained-rejection reason codes on
  abstention and schema rejection, so its terminals are graded by the same
  contract as the governed system; the concurrency workload interleaves
  categories into a fixed balanced schedule.
- Campaign executor (`evaluation/run_matrix.py`) with a parameterized matrix;
  suite validation on entry; generator options for line indices and absent
  dates; probes and load driven by the suite; complete violation export.
- Benchmark and evaluation protocol: 118-task suite with seeded generator,
  harness, scorer with three-state outcomes and adjudication, statistics,
  baselines, ablations, probes and table generation, runnable on any
  deployment with its own network, data and models.

### Documentation and packaging cleanup

- Removed the unused historical dependency freeze; active dependency pins,
  framework logic, task definitions, network/model assets and migrations remain.
- Corrected the TTL prompt and concurrency-workload argument wiring; optional
  TTL JSON export and suite validation support the own-data command sequence.
- Corrected matrix selection/offline phases, protected substituted argument
  boundaries, redacted printed passwords and consumed the configured comparison
  model list. Incompatible server-setting groups require separate execution.
- Aligned five READMEs with database ownership, actual output/metric scope and
  own-data adoption; no demonstration data or development test suite added.
- Connected the ablation table CLI branch and escaped presentation labels in
  generated LaTeX tables. Scoring definitions
  and model-facing prompts are unchanged by this cleanup.
