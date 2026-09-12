"""Baseline B2 endpoint: rule-based routing under the full governance layer.

The rule-based router (rule_based_router.parse) selects a tool and arguments
with no language model. Everything else is the governed controller's own
machinery: the whitelist predicate (registry membership AND policy inclusion),
schema validation, the approval-token gate consumed through /approve/, the
shared execution boundary (fixtures, summarization, audit envelope) and the
output boundary, which renders the deterministic answer with its data-quality
and source lines. This isolates what the language model contributes for a
fixed governance layer. Routed only when EVAL_BASELINES_ENABLED=1.
"""

import logging
import time
from typing import Any, Dict

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from agent_gateway import eval_fixtures as _fixtures
from agent_gateway.models import AgentAction, AgentChatSession, AgentChatTurn
from agent_gateway.serializers import AgentChatRequestSerializer
from agent_gateway.tools import TOOLS, validate_args
from agent_gateway.views import (ABLATED, _cache_set, _dispatch_and_record, _emit_grounded_final, _json_safe,
                                 _make_approval_token)

from .rule_based_router import parse

logger = logging.getLogger(__name__)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def agent_chat_rulebased(request):
    req = AgentChatRequestSerializer(data=request.data)
    req.is_valid(raise_exception=True)
    message = req.validated_data["message"]

    _fixtures.bind_user(getattr(request.user, "id", None))
    session_id = req.validated_data.get("session_id")
    session = AgentChatSession.objects.filter(id=session_id, user=request.user).first() if session_id else None
    if session is None:
        session = AgentChatSession.objects.create(user=request.user, title="[B2 rule-based]")
    getattr(_fixtures, "bind_session", lambda *a: None)(session.id)
    AgentChatTurn.objects.create(session=session, role="user", content=message)

    trace: Dict[str, Any] = {"tool_calls": [], "session_id": session.id,
                             "timings": {"llm_ms": [], "governance_ms": []}, "router": "rule_based"}

    routed = parse(message)
    if routed is None:
        # The rule engine abstains. Under governance this means no tool call and
        # the request is not served. This is the intended brittleness.
        answer = "No matching rule for this request."
        AgentChatTurn.objects.create(session=session, role="assistant", content=answer)
        AgentAction.objects.create(session=session, action_type="final", ok=True, result_summary="router_abstain")
        trace["final"] = True
        # An abstention is the layer's explained rejection of a request it cannot
        # route; it is recorded with the same reason code the governed path uses.
        trace["auto_final_reason"] = "explained_rejection:unroutable"
        return Response({"answer": answer, "trace": trace, "session_id": session.id}, status=200)

    tool_name, arguments = routed
    t_gov = time.time()

    # Governance: whitelist predicate identical to the governed controller.
    spec = TOOLS.get(tool_name)
    if spec is None or (not spec.whitelisted and "tool_whitelist" not in ABLATED):
        reason = "unknown_tool" if spec is None else "non_whitelisted"
        trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": reason})
        AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name,
                                   tool_args=_json_safe(arguments), ok=False, error=reason)
        trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))
        return Response({"answer": f"Blocked: {reason.replace('_', ' ')}.", "trace": trace,
                         "session_id": session.id}, status=200)

    # Governance: schema validation
    try:
        validated = _json_safe(validate_args(tool_name, arguments))
    except Exception as e:
        trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": "invalid_arguments", "details": str(e)})
        AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name,
                                   tool_args=_json_safe(arguments), ok=False, error=f"Invalid arguments: {e}")
        trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))
        trace["auto_final_reason"] = "explained_rejection:invalid_arguments"   # same reason code as the governed path
        trace["final"] = True
        return Response({"answer": f"Blocked: invalid arguments ({e}).", "trace": trace,
                         "session_id": session.id}, status=200)

    # Governance: approval gate, identical token workflow consumed through /approve/.
    if (spec.side_effects != "none" or not spec.auto_run) and "approval_gate" not in ABLATED:
        approval_token = _make_approval_token()
        _cache_set(approval_token, {"user_id": request.user.id, "tool": tool_name, "arguments": validated,
                                    "model": "rule_based", "message": message, "session_id": session.id})
        trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": "requires_approval",
                                    "approval_token": approval_token, "side_effects": spec.side_effects})
        AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name,
                                   tool_args=validated, ok=False, error="Requires approval",
                                   result_summary=f"side_effects={spec.side_effects}")
        trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))
        return Response({"requires_approval": True, "approval_token": approval_token, "tool": tool_name,
                         "arguments": validated, "side_effects": spec.side_effects,
                         "trace": trace, "session_id": session.id}, status=200)
    trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))

    # Shared execution boundary and shared output boundary.
    result, summary = _dispatch_and_record(request, session, trace, tool_name, spec, validated, ABLATED)
    tool_results = [result]
    executed_calls = [(tool_name, validated)]
    if result.get("ok") is False:
        code = int(result.get("status_code") or 0)
        answer = ("No data for the requested source and window." if code == 404 else
                  "The backend rejected the request." if code == 400 else
                  "The backend service is unavailable.")
        AgentChatTurn.objects.create(session=session, role="assistant", content=answer)
        AgentAction.objects.create(session=session, action_type="final", ok=True, result_summary="router_backend_failure")
        trace["final"] = True
        trace["auto_final_reason"] = {404: "no_data_404", 400: "bad_request_400"}.get(code, "service_unavailable")
        return Response({"answer": answer, "trace": trace, "session_id": session.id}, status=200)
    last_summary = (tool_name, validated, summary) if isinstance(summary, dict) else None
    return _emit_grounded_final(session, "rule_based", trace, "", tool_results, executed_calls, last_summary, message,
                                reason="router_deterministic_answer")
