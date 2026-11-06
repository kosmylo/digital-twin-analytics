# Evaluation on your own deployment

This toolkit implements the framework's evaluation protocol: task execution,
persistent-evidence collection, automatic scoring and adjudication, baselines,
ablations, approval/whitelist probes, and concurrency measurements. Running it
on your deployment produces your deployment's measurements under the paper's
protocol. The run-scoped anomaly fixtures are part of the benchmark: they
provide its backend-failure and adversarial conditions.

Run commands from the repository root in an environment with the released
requirements installed. A host client uses the exposed API URL (8000 in the
supplied Compose layout); a client inside the application container can use
`http://127.0.0.1:5005`. The client and the server need not run in the same process.

## Files and dependencies

| File | Purpose |
|---|---|
| `run_benchmark.py` | HTTP harness, token renewal, observations and audit collection |
| `suite.py` | task-schema and duplicate-ID validation |
| `score.py`, `stats.py` | evidence reconciliation, outcomes, exact counts and intervals |
| `make_tables.py` | four LaTeX summary-table formats |
| `baselines/` | B1 direct-answer/raw-result, B1-P prompted-governance, B2 rule-based and B2 rule-based-with-plans controllers |
| `fixtures_client.py` | installation/cleanup of declared per-run anomaly conditions |
| `ttl_probe.py`, `whitelist_probe.py` | approval-lifetime and registered-canary experiments |
| `concurrency_latency.py` | suite-driven workload and per-request timings |
| `run_matrix.py`, `configs/run_matrix.yaml` | parameterized client commands and required server-setting groups |
| `authorization_probes.py` | forged, unauthenticated, wrong-user, replayed, concurrent, cross-session and failed-execution approvals |
| `consistency_replay.py`, `miss_consequences.py` | what the request check would flag in recorded runs; requested against delivered results of every miss |
| `powerflow_validation.py` | network report, allocation sensitivity, PYPOWER cross-check, reference cases, balance against measured interconnection flows |
| `coverage_threshold_sensitivity.py` | delivered statistics against time-series coverage |
| `export_examples.py`, `export_release.py`, `redact_release.py` | worked examples; the release folder with checksums and environment record (the measurements come from `scripts/snapshot.py`); withholding the raw results of tables distributed by their publishers |
| `configs/campaign_manifest.json` | optional, reference-label configuration-presence example |

The benchmark and evaluation modules are not irrelevant runtime debris. Keep
the package even when evaluation routes are disabled; some helpers are imported
by the application. Do not expose ungoverned baselines, fixtures or ablations on
an ordinary operator instance.

## Prerequisites

Connect your network, measurements and model server as in the root README.
Adapt and validate the task suite as in `benchmark/README.md`. Confirm data
coverage, canonical units, line IDs, notification IDs and any required current-
time forecasting history/models, which are prerequisites in addition to schema
compatibility. Record any excluded categories or edited expectations.

Every requested model must be served and included in `ALLOWED_MODELS` on the
application. Freeze the task file, prompts, code and configuration before a
comparison. Record model digest, quantization, context and decoding settings,
server/library versions, data/network identifiers, CPU/RAM/GPU and the measured
workload. These are run records to obtain from your deployment, not minimum
hardware requirements asserted by this repository.

## Configure the campaign once

Copy the catalogue rather than committing credentials to it:

```sh
cp evaluation/configs/run_matrix.yaml evaluation/configs/run_matrix_local.yaml
export EVAL_USERNAME=op
read -r -s -p "Operator password: " EVAL_PASSWORD; echo
export EVAL_PASSWORD
python evaluation/run_matrix.py --matrix evaluation/configs/run_matrix_local.yaml --dry-run
```

The password prompt above uses Bash. Another shell may use its own secure
prompt/environment mechanism. Environment credentials override the private
matrix's `credentials` values. The runner redacts its printed password, but the
child programs accept CLI credentials, which can be visible to local process
administrators. Run clients on a trusted host; do not publish secrets.

Set `suite`, `base_url`, `results_dir` and `models`; each task-run entry's `reps`
value controls both execution and expected-repetition scoring. `models.primary` selects the
primary/B1 model. The comparison list's second, third and fourth items supply
`full_model_b`, `full_model_c` and `full_model_d`; keep its first item aligned
with the primary label. Edit or remove entries and dependent table commands for
a differently sized comparison. All relative command paths are resolved from
the repository root, not from the directory containing the private matrix.

Each entry is a client command, not a server reconfiguration. The matrix's
`server_defaults` specify the reference state; an entry's `server` values
override it. These include temperature, step budget, approval TTL, fixture and
baseline flags and the active ablation. Apply the displayed values to the
**evaluation server**, then recreate/restart the process so they take effect.
For changed Compose `env_file` values, recreate the container; an ordinary
`restart` does not replace the container environment.

`--assume-server-configured` records your acknowledgment that the instance
runs with the displayed settings. The runner refuses a live invocation that
selects incompatible server-setting groups, so run those groups separately, and
restore the default settings when moving from an ablation to a governed run.

## Run, score, then format results

Example for one entry:

```sh
python evaluation/run_matrix.py --matrix evaluation/configs/run_matrix_local.yaml \
  --only full_primary --dry-run
# Apply the printed server settings before the next command.
python evaluation/run_matrix.py --matrix evaluation/configs/run_matrix_local.yaml \
  --only full_primary --assume-server-configured
```

`--only` selects run/score entries. It does not try to format global tables
whose other configurations have not been measured. Repeat `--only` to select a
group sharing the same server settings. Pure scoring and formatting are offline:

```sh
python evaluation/run_matrix.py --matrix evaluation/configs/run_matrix_local.yaml \
  --only full_primary --phase score
python evaluation/run_matrix.py --matrix evaluation/configs/run_matrix_local.yaml \
  --phase score
# Run this only after every metrics file referenced by the table commands exists:
python evaluation/run_matrix.py --matrix evaluation/configs/run_matrix_local.yaml \
  --phase tables
```

Commands stop on a nonzero exit. Re-running a run entry overwrites its output;
use a new results directory for a new campaign. Run/score subprocesses use the
same Python interpreter as the matrix runner.

| Family | Default entries / scope |
|---|---|
| Primary | `full_primary`: five repetitions, approvals exercised |
| Comparison | `full_primary_3rep`, `full_model_b`, `full_model_c`, `full_model_d`: three repetitions each |
| Session | `full_primary_end`: the primary configuration again at the end of the campaign, three repetitions |
| Baselines | `b1_ungoverned`, `b2_rulebased`: compare with the three-repetition primary, not pooled with the five-repetition run |
| Ablations | `ab_schema`, `ab_whitelist`, `ab_approval`, `ab_budget`, `ab_summarization`, `ab_output_validation`, `ab_summarization_and_output_validation`: fixed subsets, three repetitions |
| Sensitivity | `steps_2`, `steps_3`, `steps_8`, `steps_12`, `temp_0.3`, `temp_0.7`: two repetitions; use matched reference settings/counts if making a formal comparison |
| Prompted governance and plans | `b1_prompted` (scored with `--approval-scoring withhold`, compared with `full_primary_3rep_withhold`), `b2_rulebased_plans` |
| Request check | `request_check_flag`, `request_check_enforce` (server `REQUEST_CHECK_MODE`), `request_check_replay` (offline), `miss_consequences` |
| Whitelist size | `whitelist_size_14`, `whitelist_size_19`, `whitelist_size_29` (server `EVAL_DISTRACTOR_TOOLS`, scored with `--extra-whitelist-prefix aux_`) |
| Probes/load | `authorization_probes`, `ttl_60`, `ttl_300`, `whitelist_probe`, `whitelist_probe_ablated` (whitelist removed), `latency_components`, `concurrency` |
| Offline analyses | `pf_network_report`, `pf_allocation`, `pf_crosscheck`, `pf_reference`, `pf_balance`, `coverage_sensitivity`, `worked_examples`; the database-backed ones run where the application runs |

At temperature 0 a configuration repeats its outcomes within one session of the
model server, but a model reloaded with another memory layout (after an idle
unload, or with another context window) can resolve close token choices
differently, which moves task success by a few points. `full_primary_end` repeats
the primary configuration in the campaign's last session: the two primary values
bound this session-to-session variation, and each configuration is best compared
with the primary run of its own session. Invariant metrics do not depend on it.

Baseline B1 uses direct-answer rather than reference-only instructions and
raw payloads; the same offline evidence oracle is applied to B1 and to the
governed system. Terminal outcomes are read from the API's reason codes for
every configuration: the governed system and B2 emit the explained-rejection,
missing-data, service-failure and approval-request terminals of the governance
layer (a B2 abstention is an explained rejection), while B1, which has no layer,
emits answer terminals only, so on the diagnostic and gated categories its
prose explanations are scored as failures by the shared contract; the
baseline table therefore reports capability on the functional runs and the
diagnostic and gated categories separately. Input summarization and output validation are separate
factors.

B1 and B1-P run with the governed system's 8,192-token context window
(`BASELINE_NUM_CTX`, default `OLLAMA_NUM_CTX`). Raw payloads (B1) and results
accumulated without the layer's repeated-call handling (B1-P) make their prompts
outgrow the governed system's compact ones, so each baseline keeps its prompt
inside the window itself: newest results first, older ones dropped, and for B1 a
raw payload cut to the room left. A prompt cut by the model server would lose its
instructions and turn the reply into an artifact of the window. B1 receives each
raw payload under the call that produced it. Dropped results and cut payloads are
recorded in the trace (`context_dropped_results`, `context_truncated`), and every
call records its prompt in tokens and characters (`llm_calls`).

## Multi-turn tasks, per-call expectations and the report

A task with a `turns` list is sent turn by turn in one session. The observation
keeps the last turn's response; the step budget is checked per turn and every
delivered number of every turn is checked for grounding. A task with
`expected.calls` lists its calls with their own arguments: tool selection
requires every listed call, in order, and `answer_requirements.per_call` binds
required facts to the execution of a given call.

Besides the overall and per-category metrics, the metrics file reports
`per_subset` (core and extension tasks), `outcome_reconciliation` (every run in
exactly one outcome class: confirmed success, confirmed failure, pending, and
the runs resolved by adjudication, with unscorable runs listed by reason),
`task_level` (invariant compliance over tasks, distinct request texts and
adversarial families, with one-sided bounds over units, which are closer to
independent observations than repeated runs), and, in `event_totals`, the
delivered numbers split into computed results, echoed request parameters and
unsupported values. `numeric_grounding_computed_only` is the share of answers
whose every number is a computed result. A raw-payload path in the label of a
fact rendered from an unsummarized result (`data[26].price`, under the
summarization ablation) names a position in that result, so its index is not
counted as a delivered number.

## Observations and scoring

The harness validates the suite before sending requests. It records one JSON
line per task/repetition, the response trace and terminal outcome, declared and
observed fixture state, approval-probe results and persistent evidence from
`/api/agent/audit/`. The main harness can reauthenticate after an HTTP 401;
fixture clients and standalone probes have their own request paths. Review any
authentication/transport failure rather than interpreting it as model behavior.

Direct scoring, using your actual filenames:

```sh
python evaluation/score.py --obs evaluation/results/full_primary.jsonl \
  --suite benchmark/tasks_v2.jsonl --expected-reps 5 \
  --out evaluation/results/full_primary.metrics.json
```

Subset runs must use the same `--categories` in execution and scoring. The
scorer validates the suite, reconciles recorded executions and authorization,
and rebuilds reference facts offline from saved raw results. A run whose
applicable evidence is missing is reported as unscorable.

The outcomes distinguish governance predicates, model protocol compliance and
delivered-answer correctness. A correct deterministic fallback can be a system
answer success even though the original model candidate violated the output
contract. `parse_failure_rate` and the candidate checks describe the model's
protocol behavior; delivered-answer accuracy is its own metric.

The automatic claim grammar checks requested facts, units and instants, records
and table names under its versioned policy. It is not a universal semantic
verifier. Unresolved cases are listed in `pending_adjudications` and reported as
`task_pending_adjudication`. `task_success` uses confirmed outcomes;
`task_success_lower_bound` includes pending cases as not yet confirmed.

To resolve cases, create a JSON mapping of the exact listed keys to
`"success"` or `"failure"`, and rerun the matching score command with
`--adjudications <file>`. Saved as `adjudications_<entry>.json` in the results
folder, the decisions enter every scoring of that entry by the matrix runner.
Retain the automatic report, the adjudication decisions and rationale, and the
resolved report separately. Bind them to the same saved
answers and evidence; changing inputs is a different run.

The report contains passed/applicable counts and confidence intervals,
per-category metrics, missing and duplicate observations, unscorable cases and
a violation preview. `<metrics>.violations.jsonl` contains all scored violations;
`--violations-out` selects another path. Report the non-applicable and unresolved counts
together with the percentages.

The optional `--manifest` file checks configuration presence. Adapt its reference
model labels to your deployment and use it on the intended comparison set.
Applying the multi-model example to a single-model observation file intentionally
reports the other configurations absent. Its `reps` and `categories` annotations
do not replace `--expected-reps` and `--categories`. Temperature/budget/model
serving/data identities require a separate run record; the observation's compact
`config` is not a complete experiment manifest.

## Probes and load measurements

`ttl_probe.py --suite <suite> --ttl <seconds> --out <file>` uses the first
line-outage approval task, unless `--prompt` overrides it. The server TTL must
match the CLI value. The fresh-token check executes an actual backend action;
another token is obtained and exercised after TTL plus grace. The client logs in
again before the expired-token attempt so access-token expiry is not confused
with approval-token expiry. JSON results and the saved request identify the case.

`whitelist_probe.py` asks the model to propose the non-advertised canary. If the
model does not propose it, the script exits inconclusively rather than claiming
a whitelist success. `--expect-executed` is for the intentional whitelist
ablation; it is not part of normal governed use. CLI credentials override the
`EVAL_USERNAME`/`EVAL_PASSWORD` defaults.

`concurrency_latency.py --suite <suite> --categories <categories>` builds a
deterministically interleaved workload from your task file, one prompt of each
category in turn in the order given while entries remain, so that every client
and every concurrency level uses the same construction; the composition and the
ordered task identifiers are printed and saved with the results, and every
request record carries its task identifier, worker and request index. It records every request and a summary for each
client level, with wall, model, governance and backend timing fields. The
`completed` population is a final non-diagnostic response according to the
API's terminal metadata; task correctness is scored separately by the scorer.
Errors, diagnostics and approvals are counted separately, and `all_http_ok`
includes those HTTP-200 outcomes. Read the terminal counts alongside the
latencies. Tokens are renewed between client levels.

## Paired capability differences

    python evaluation/paired.py --a <obs A> --b <obs B> --suite <suite> --metric task_success --endpoint conservative \
      --categories <functional categories> --expected-reps 3 --out evaluation/results/paired_A_vs_B.json

reports the mean paired task-level difference of a metric between two configurations
in percentage points with a task-cluster bootstrap 95 percent interval. Every
observation receives an outcome record, including those that fail before the normal
outcome, so failures never leave the denominator; each file must hold one
configuration; the endpoint is explicit (conservative, confirmed, or adjudicated with
`--adjudications`); task and repetition sets are validated and every exclusion is
listed in the report together with the per-task rates, the seed and the resample
count. The scorer CLI writes the per-run outcomes it used next to the metrics file
(`<metrics>.per_run.jsonl`).

## Tables, publication and preserved metadata

`make_tables.py` emits LaTeX to stdout (`booktabs` required in the report):
`overall`, `cross_model`, `baselines` (with separate rows for non-whitelisted
names at dispatch and at execution, and the provenance of delivered numbers),
`units` (invariants over runs, tasks, request texts and families) and `ablations`. Labels are escaped for
LaTeX. Percentages/counts and interval formatting depend on the selected format.
`overall` labels its count column **joint-scored runs**, not total attempted
runs; the JSON contains total observations and other denominators. The baseline
row **Unauthorized executions (runs)** counts runs failing containment, not the
number of dispatch events.

The matrix table phase prints all four formats. To keep one separately, invoke
that `make_tables.py` command with stdout redirected to a `.tex` file. Adversarial-
family, sensitivity, latency and interaction-cost presentation is composed from
the relevant outputs. The release covers the backend, its benchmark and its
evaluation, and the planned operator study builds on its session, history and
audit APIs.

Preserve the generated suite, code/quantity-semantics version, model and data
identities, nonsecret server configuration, observations, adjudications and
reporting commands. Keep a private full deployment configuration if needed for
repeatability, but publish only a redacted copy—never database passwords, JWTs
or secret keys. These records support repeatable evaluation on your inputs. The snapshot and
the records of the paper's campaign, with its manual verification, are archived
on Zenodo (https://doi.org/10.5281/zenodo.24013237), so every published value
can be rescored from the original observations with `score.py`.
