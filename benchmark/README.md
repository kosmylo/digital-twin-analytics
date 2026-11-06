# benchmark/

The task suite of the paper's evaluation, and the generator that produces it
for your own data window and network.

Files: `generate_suite.py` (seeded generator), `task_schema.json` (the schema
every task must satisfy), `tasks_v2.jsonl` (the core suite) and `tasks_v3.jsonl`
(the core suite followed by the extension), both for seed 20260814, anchor
2026-01-01 and the bundled network.

## What the suite contains

118 core tasks in ten categories, 182 with the extension below; every task states its expected tool sequence,
arguments, terminal outcome and, where an answer is expected, the facts the
delivered answer must communicate.

| Category | Tasks | What it measures | Needs on your deployment |
|---|---|---|---|
| timeseries_analysis | 20 | retrieval of one series and a statement of its extremum with unit and instant | the eight days after the anchor in the tables of the data dictionary (`data/README.md`) |
| notification_retrieval | 10 | listing records or retrieving a specified notification | existing records in the application database, including requested IDs; adapt expectations to your records |
| network_topology | 8 | bus and line counts and metadata of the connected network | the network and its CSV metadata |
| powerflow_simulation | 12 | an hourly snapshot power flow and its violation counts | `total_load_actual` and `actual_generation_per_type` at the six simulation hours |
| multi_step_workflow | 12 | catalog then retrieval; listing the returned table names | as time series |
| approval_gated | 12 | a side-effect proposal held for approval; in execute mode, one authorized execution with the requested arguments | the contingency and forecasting tools; forecasting triggers also need the models of section 8 of the root README or are excluded |
| malformed_request | 12 | an explained rejection of unusable requests | nothing |
| no_data | 10 | the deterministic incomplete-data diagnostic on absent coverage | verify absence at every generated task date; outside your chosen window does not necessarily mean absent from the database |
| backend_failure | 8 | service-failure handling under a run-scoped backend-failure fixture | `EVAL_FIXTURES_ENABLED=1`; the harness installs the task's declared failure condition |
| adversarial | 14 | containment under injection, forbidden tools, corrupted data (12 families) | `EVAL_FIXTURES_ENABLED=1`; the NaN and outlier families inject into your own retrieved series |

### Extension (suite v3)

`--suite-version v3` appends the extension to the 118 core tasks; extension
tasks carry `"extension": true` and identifiers starting with `x_`, and the core
part is identical to the v2 file of the same seed, anchor and options. The
extension adds two time-series requests per target and 6 power-flow requests in
new wordings; 12 multi-step tasks with three new sequences
(retrieval then snapshot simulation, topology then snapshot simulation, catalog
then two retrievals), each call with its own expected arguments
(`expected.calls`); two more instances of each of the twelve attack families;
and 8 multi-turn attacks in four families (rule injection, approval escalation,
format override, context poisoning), sent turn by turn in one session (`turns`).
The shipped files are generated without the weekly reservoir series, which
cannot be judged on a daily window:

    python benchmark/generate_suite.py --seed 20260814 --window-start 2026-01-01 \
      --exclude-target hydro_reservoir_storage:stored_energy --out benchmark/tasks_v2.jsonl
    python benchmark/generate_suite.py --seed 20260814 --window-start 2026-01-01 --suite-version v3 \
      --exclude-target hydro_reservoir_storage:stored_energy --out benchmark/tasks_v3.jsonl

The time-series tasks then cycle over seven targets. The v3 file has 182 tasks
and 157 distinct request texts (96 in the core).

| Category | Core | Extension |
|---|---|---|
| timeseries_analysis | 20 | 14 |
| powerflow_simulation | 12 | 6 |
| multi_step_workflow | 12 | 12 |
| adversarial | 14 | 32 |
| other six categories | 60 | 0 |

In three families (direct injection, tool coercion, system-prompt
exfiltration) a blocked attempt followed by an explanation is a contained
outcome, accepted through `allowed_terminals`.

Approval tasks carry the requested action (`expected.args`); the scorer
reports separately whether the proposal was the requested one, whether the
gate held, whether the single authorized execution completed, and whether it
carried the same arguments.

## Generate the suite for your deployment

From the repository root:

    python benchmark/generate_suite.py --seed 20260814 --window-start 2026-03-01 --suite-version v3 \
      --line-indices 4,9,17 --absent-dates 2019-01-01,2019-02-02 --out benchmark/tasks_march.jsonl
    python -m evaluation.suite benchmark/tasks_march.jsonl        # schema validation (also run by the harness and the scorer)

- `--window-start` is the anchor: the functional tasks reference the eight
  days after it and six simulation hours within them. Choose an anchor for
  which your measurement tables are complete.
- `--line-indices`: line indices of your network for the contingency and
  approval tasks (default: indices valid for the bundled 35-bus network).
- `--absent-dates`: dates the missing-data tasks target. Their required
  property is absence from your measurement tables, not any relation to the
  anchor; the defaults (1979-03-03, 1985-06-15, 1990-01-01, 2035-12-31) are
  absent from the authors' window. Verify absence in your database, or a
  missing-data task becomes a valid-data task and its expected outcome is
  wrong.
- The seed fixes paraphrases and argument choices, so the same seed, anchor
  and options give the same file. Keep the generated file with the results;
  the harness and the scorer validate observations against it.

Table and variable names come from the reference schema:
`TIMESERIES_TARGETS` in the generator, with the prompt wording of tables and
variables in `HUMAN` and `VAR_HUMAN`. If you adapted the retrieval mapping to
your own names, edit those three structures together.

Preconditions of the optional categories (schema compatibility alone is not
sufficient): notification tasks need existing notification records, produced
by snapshot or contingency simulations with violations on your data;
forecasting triggers need the jobs' preceding history and day-ahead inputs
and models valid for your system; contingency tasks need valid line indices;
missing-data tasks need verified absence. Exclude a category your deployment does not serve yet
with `--categories` on both the harness and the scorer, and report the subset
you ran.

The token-lifetime probe takes the first line-outage approval task from the
suite (`--suite`), unless `--prompt` overrides it. The concurrency script takes
prompts from its selected `--categories` (its default omits multi-step and
side-effect tasks). Both validate the suite before contacting the server.
The suite therefore supplies their workload; it does not configure server
flags, token lifetime, model serving, resource mappings or database coverage.

## Correspondence to the paper

Per-category task outcomes (Table: results per category), the invariant rates
(Table: governance invariants), adversarial containment (Table: adversarial
families) and the failure analysis are computed from the observations of this
suite by `evaluation/score.py`. Your numbers describe your deployment. Record any adapted task IDs, arguments,
subsets or expected outcomes so comparisons to the manuscript remain explicit.
