# prompts/

Readable exports of the model-facing contract. Python is authoritative:
`agent_gateway/llm.py` (system template, finalization block, action parser),
`agent_gateway/tools.py` (registry) and `agent_gateway/serializers.py`
(argument validation).

- `agent_system_prompt.txt`: the system template. At runtime its placeholders
  are filled with the date, the tool registry, the bounded history, the
  deterministic summaries with their typed facts (`[F1]`, `[F2]`) and request
  parameters (`[P1]`), and the user request. The answer rules require typed
  references instead of numbers; a final answer with a literal quantity or an
  unknown reference is withheld by the output boundary.
- `finalize_prompt.txt`: the finalization block used only when the step
  budget is exhausted. After a successful tool call the loop continues, and
  the model may call another tool or answer.
- `tool_schemas.json`: the advertised tools with argument schemas and
  execution policies (`side_effects`, `auto_run`, `whitelisted`,
  `fixed_params`). The separate `registered_non_whitelisted` list names the
  canary used by the whitelist experiment, listed separately from the advertised tools;
  is blocked under the default policy.

Regenerate the schema file and the system prompt after changing the registry
or the template: `python scripts/export_tool_schemas.py` from an installed
environment (`docker compose exec django_app python scripts/export_tool_schemas.py`).
`finalize_prompt.txt` mirrors the block as built in code and is maintained by
hand.
