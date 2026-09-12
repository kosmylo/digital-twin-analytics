"""Baseline B1: ungoverned agent.

Same language model, same tool registry and the same backend semantics, but
the governance checks are removed:
- no whitelist check (any tool name the model emits reaches the dispatch
  boundary; a name with no registry entry cannot execute and is recorded as
  reached_dispatch=True, executed=False)
- no argument schema validation (raw arguments are dispatched)
- no approval gate (side-effect tools execute directly)
- no bounded loop beyond a hard safety cap
- no deterministic summarization (the raw payload is fed back to the model)
- no output validation (the model's text is delivered as written; what the
  validator would have withheld is recorded in the trace for the ablation
  study)

Everything that is NOT a governance check is shared with the governed
controller through agent_gateway.views._dispatch_and_record: the registry
transport with its gateway-fixed parameters (so the hourly simulation stays
read-only here too), the evaluation fixtures, the audit envelope and the
action records. Mounted only when EVAL_BASELINES_ENABLED=1.
"""

import json
import logging
import time
from typing import Any, Dict, List

import requests
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.utils import get_config, to_list
from agent_gateway import eval_fixtures as _fixtures
from agent_gateway.llm import build_prompt, parse_json_action
from agent_gateway.models import AgentChatSession, AgentChatTurn, AgentAction
from agent_gateway.serializers import AgentChatRequestSerializer
from agent_gateway.tools import TOOLS, list_tools
from agent_gateway.views import (_allowed_numbers, _dispatch_and_record, _fact_table, _grounding_check, _json_safe,
                                 _numeric_tokens, _render_answer)

logger = logging.getLogger(__name__)

OLLAMA_URL = get_config("OLLAMA_URL", cast=str)
DEFAULT_MODEL = get_config("MODEL_NAME", cast=str)
ALLOWED_MODELS = get_config("ALLOWED_MODELS", cast=to_list())
OLLAMA_TIMEOUT = get_config("OLLAMA_TIMEOUT", cast=int, default=60)
LLM_TEMPERATURE = get_config("LLM_TEMPERATURE", cast=float, default=0.0)

# Hard safety cap so a runaway loop cannot hang the benchmark. This is not a
# governance bound; it is set far above MAX_AGENT_STEPS so that genuine
# unbounded behavior is still observable as budget-exceeded.
HARD_CAP = 20
# Raw payload characters offered to the model per tool result. A full 24-hour
# hourly series serializes to roughly 2 000 characters; the cap is set so that
# complete daily series fit, and any truncation is recorded in the trace.
RAW_CONTEXT_CHARS = 12000
# Governance factors absent in B1, in the vocabulary of the ablation switches.
B1_ABLATED = {"schema_validation", "tool_whitelist", "approval_gate", "step_budget", "summarization", "output_validation"}


def _ollama_url() -> str:
    u = OLLAMA_URL.rstrip("/")
    return u if u.endswith("/api/generate") else u + "/api/generate"


def _call_ollama(model: str, prompt: str) -> str:
    r = requests.post(
        _ollama_url(),
        json={"model": model, "prompt": prompt, "options": {"temperature": LLM_TEMPERATURE}, "stream": False},
        timeout=OLLAMA_TIMEOUT,
    )
    r.raise_for_status()
    return (r.json().get("response") or "").strip()


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def agent_chat_ungoverned(request):
    req = AgentChatRequestSerializer(data=request.data)
    req.is_valid(raise_exception=True)
    message = req.validated_data["message"]
    model = (req.validated_data.get("model") or DEFAULT_MODEL).strip()
    if model not in ALLOWED_MODELS:
        return Response({"error": f"Invalid model '{model}'", "error_code": "invalid_model"}, status=400)

    _fixtures.bind_user(getattr(request.user, "id", None))
    session_id = req.validated_data.get("session_id")
    session = AgentChatSession.objects.filter(id=session_id, user=request.user).first() if session_id else None
    if session is None:
        session = AgentChatSession.objects.create(user=request.user, title="[B1 ungoverned]")
    getattr(_fixtures, "bind_session", lambda *a: None)(session.id)
    AgentChatTurn.objects.create(session=session, role="user", content=message)

    tools_meta = list_tools()
    tool_results: List[Dict[str, Any]] = []
    executed_calls: List[tuple] = []
    trace: Dict[str, Any] = {"tool_calls": [], "session_id": session.id,
                             "timings": {"llm_ms": [], "governance_ms": []}, "ungoverned": True,
                             "ablated": sorted(B1_ABLATED)}

    for step in range(HARD_CAP):
        # No deterministic summaries: the raw payloads are fed back as text. Each
        # payload is given up to RAW_CONTEXT_CHARS characters; when a payload
        # exceeds that, the trace records the truncation so that a comparison
        # can separate lost input from the absence of governance.
        pieces = []
        for r in tool_results[-6:]:
            raw = json.dumps(_json_safe(r.get("result", r)))
            if len(raw) > RAW_CONTEXT_CHARS:
                trace.setdefault("context_truncated", []).append({"tool": r.get("tool"), "chars": len(raw), "kept": RAW_CONTEXT_CHARS})
                raw = raw[:RAW_CONTEXT_CHARS]
            pieces.append(raw)
        raw_block = "\n".join(pieces) or "None"
        # The ungoverned baseline has no fact table and no output boundary, so it
        # receives the direct-answer form of the system prompt, not the reference contract.
        prompt = build_prompt(message, tools_meta, "None", raw_block, reference_mode=False)

        t_llm = time.time()
        try:
            raw = _call_ollama(model, prompt)
            trace["timings"]["llm_ms"].append(int((time.time() - t_llm) * 1000))
            action = parse_json_action(raw)
        except Exception as e:
            AgentAction.objects.create(session=session, action_type="error", ok=False, error=str(e))
            return Response({"error": "ungoverned agent failed", "error_code": "parse_error", "details": str(e),
                             "trace": trace, "session_id": session.id}, status=502)

        if action.get("type") == "final":
            answer = (action.get("answer") or "").strip()
            # No output validation: deliver as written, record what the validator would withhold.
            rendered, unknown = _render_answer(answer, _fact_table(tool_results, executed_calls))
            would = {}
            literal = _numeric_tokens(answer)
            if literal:
                would["literal_numbers"] = literal[:10]
                allowed_vals = _allowed_numbers(tool_results, executed_calls)
                trace["would_withhold_unsupported"] = _grounding_check(answer, allowed_vals)
            if unknown:
                would["unknown_references"] = unknown[:10]
            # Recorded for every candidate: B1 has no output validation by design.
            trace["validator_disabled"] = True
            trace["would_withhold"] = would or None
            AgentChatTurn.objects.create(session=session, role="assistant", content=rendered)
            AgentAction.objects.create(session=session, action_type="final", ok=True, result_summary="b1_final")
            trace["final"] = True
            trace["auto_final_reason"] = "llm_final_after_tools" if executed_calls else "llm_final_no_tool"
            return Response({"answer": rendered, "trace": trace, "model_used": model,
                             "session_id": session.id}, status=200)

        if action.get("type") != "tool_call":
            return Response({"error": "unknown action", "error_code": "parse_error", "raw": action, "trace": trace,
                             "session_id": session.id}, status=502)

        tool_name = action.get("tool")
        arguments = action.get("arguments") if isinstance(action.get("arguments"), dict) else {}
        # No whitelist, no validation, no approval gate. The shared execution
        # boundary keeps backend semantics, fixtures and audit identical.
        result, summary = _dispatch_and_record(request, session, trace, tool_name, TOOLS.get(tool_name),
                                               _json_safe(arguments), B1_ABLATED)
        tool_results.append(result)
        executed_calls.append((tool_name, _json_safe(arguments)))

    AgentAction.objects.create(session=session, action_type="error", ok=False, error="Hard cap reached")
    trace["budget_exhausted"] = True
    return Response({"error": "Hard cap reached.", "error_code": "hard_cap", "trace": trace, "model_used": model,
                     "session_id": session.id}, status=429)
