# Changelog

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
