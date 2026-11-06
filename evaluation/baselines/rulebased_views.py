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
from agent_gateway import consistency as C
from agent_gateway import views as _gw
from agent_gateway.views import (ABLATED, _auto_finalize_from_summary, _cache_set, _dispatch_and_record,
                                 _emit_grounded_final, _fact_table, _fallback_variables, _json_safe, _make_approval_token,
                                 _rendered_numbers, _tadd)

from .rule_based_router import parse, plan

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

    # Governance: request-to-call consistency, when enabled on the instance.
    blocked = _request_check_block(session, trace, message, tool_name, validated, t_gov)
    if blocked is not None:
        return blocked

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


def _request_check_block(session, trace, message, tool_name, validated, t_gov):
    """The governed path's request check for a routed call (REQUEST_CHECK_MODE).
    The router cannot correct a call, so enforce and clarify both end the turn
    with the explained rejection; flag records the finding and lets it run."""
    mode = _gw.REQUEST_CHECK_MODE
    if mode == "off":
        return None
    mismatches = C.check_call(message, tool_name, validated)
    if not mismatches:
        return None
    detail = C.describe(mismatches)
    trace.setdefault("request_check", []).append({"tool": tool_name, "arguments": validated, "mismatches": mismatches, "mode": mode})
    if mode == "flag":
        return None
    trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": "request_mismatch", "details": detail})
    AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name, tool_args=validated, ok=False,
                               error=f"Request mismatch: {detail}")
    trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))
    trace["final"] = True
    trace["auto_final_reason"] = "clarification_request" if mode == "clarify" else "explained_rejection:request_mismatch"
    answer = f"Blocked: request mismatch ({detail})."
    AgentChatTurn.objects.create(session=session, role="assistant", content=answer)
    return Response({"answer": answer, "trace": trace, "session_id": session.id}, status=200)


def _route_step(request, session, trace, message, tool_name, arguments):
    """Governance for one routed call, identical to the single-action endpoint.
    Returns ("response", Response) when the turn ends here (blocked, rejected,
    approval requested) or ("executed", result, summary, validated)."""
    t_gov = time.time()
    spec = TOOLS.get(tool_name)
    if spec is None or (not spec.whitelisted and "tool_whitelist" not in ABLATED):
        reason = "unknown_tool" if spec is None else "non_whitelisted"
        trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": reason})
        AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name,
                                   tool_args=_json_safe(arguments), ok=False, error=reason)
        return ("response", Response({"answer": f"Blocked: {reason.replace('_', ' ')}.", "trace": trace,
                                      "session_id": session.id}, status=200))
    try:
        validated = _json_safe(validate_args(tool_name, arguments))
    except Exception as e:
        trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": "invalid_arguments", "details": str(e)})
        AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name,
                                   tool_args=_json_safe(arguments), ok=False, error=f"Invalid arguments: {e}")
        trace["auto_final_reason"] = "explained_rejection:invalid_arguments"
        trace["final"] = True
        return ("response", Response({"answer": f"Blocked: invalid arguments ({e}).", "trace": trace,
                                      "session_id": session.id}, status=200))
    blocked = _request_check_block(session, trace, message, tool_name, validated, t_gov)
    if blocked is not None:
        return ("response", blocked)
    if (spec.side_effects != "none" or not spec.auto_run) and "approval_gate" not in ABLATED:
        approval_token = _make_approval_token()
        _cache_set(approval_token, {"user_id": request.user.id, "tool": tool_name, "arguments": validated,
                                    "model": "rule_based_plans", "message": message, "session_id": session.id})
        trace["tool_calls"].append({"tool": tool_name, "blocked": True, "reason": "requires_approval",
                                    "approval_token": approval_token, "side_effects": spec.side_effects})
        AgentAction.objects.create(session=session, action_type="blocked", tool_name=tool_name, tool_args=validated,
                                   ok=False, error="Requires approval", result_summary=f"side_effects={spec.side_effects}")
        trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))
        return ("response", Response({"requires_approval": True, "approval_token": approval_token, "tool": tool_name,
                                      "arguments": validated, "side_effects": spec.side_effects, "trace": trace,
                                      "session_id": session.id}, status=200))
    trace["timings"]["governance_ms"].append(int((time.time() - t_gov) * 1000))
    result, summary = _dispatch_and_record(request, session, trace, tool_name, spec, validated, ABLATED)
    return ("executed", result, summary, validated)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def agent_chat_rulebased_plans(request):
    """Baseline B2 with fixed multi-step plans: the router's plan (rule_based_router.plan)
    is executed step by step through the same governance as the single-action
    endpoint, and the deterministic renderings of every executed result are
    delivered together, so a multi-step request is served without a language model."""
    req = AgentChatRequestSerializer(data=request.data)
    req.is_valid(raise_exception=True)
    message = req.validated_data["message"]
    _fixtures.bind_user(getattr(request.user, "id", None))
    session_id = req.validated_data.get("session_id")
    session = AgentChatSession.objects.filter(id=session_id, user=request.user).first() if session_id else None
    if session is None:
        session = AgentChatSession.objects.create(user=request.user, title="[B2 rule-based with plans]")
    getattr(_fixtures, "bind_session", lambda *a: None)(session.id)
    AgentChatTurn.objects.create(session=session, role="user", content=message)
    trace: Dict[str, Any] = {"tool_calls": [], "session_id": session.id,
                             "timings": {"llm_ms": [], "governance_ms": []}, "router": "rule_based_plans"}

    steps = plan(message)
    if not steps:
        answer = "No matching rule for this request."
        AgentChatTurn.objects.create(session=session, role="assistant", content=answer)
        AgentAction.objects.create(session=session, action_type="final", ok=True, result_summary="router_abstain")
        trace["final"] = True
        trace["auto_final_reason"] = "explained_rejection:unroutable"
        return Response({"answer": answer, "trace": trace, "session_id": session.id}, status=200)
    trace["plan"] = [[t, a] for t, a in steps]

    tool_results, executed_calls = [], []
    for tool_name, arguments in steps:
        out = _route_step(request, session, trace, message, tool_name, arguments)
        if out[0] == "response":
            return out[1]
        _, result, summary, validated = out
        tool_results.append(result)
        executed_calls.append((tool_name, validated))
        if result.get("ok") is False:
            code = int(result.get("status_code") or 0)
            answer = ("No data for the requested source and window." if code == 404 else
                      "The backend rejected the request." if code == 400 else "The backend service is unavailable.")
            AgentChatTurn.objects.create(session=session, role="assistant", content=answer)
            AgentAction.objects.create(session=session, action_type="final", ok=True, result_summary="router_backend_failure")
            trace["final"] = True
            trace["auto_final_reason"] = {404: "no_data_404", 400: "bad_request_400"}.get(code, "service_unavailable")
            return Response({"answer": answer, "trace": trace, "session_id": session.id}, status=200)
        if isinstance(summary, dict) and summary.get("warning") == "incomplete_timeseries":
            return _emit_grounded_final(session, "rule_based_plans", trace, "", tool_results, executed_calls,
                                        (tool_name, validated, summary), message, reason="router_deterministic_answer")

    if len(executed_calls) == 1:
        tool_name, validated = executed_calls[0]
        return _emit_grounded_final(session, "rule_based_plans", trace, "", tool_results, executed_calls,
                                    (tool_name, validated, tool_results[0].get("summary")), message,
                                    reason="router_deterministic_answer")
    # Composite deterministic answer: the rendering of every executed result, in order.
    t0 = time.time()
    facts = _fact_table(tool_results, executed_calls)
    parts, shown = [], []
    for ci, (r, (tool_name, validated)) in enumerate(zip(tool_results, executed_calls), start=1):
        sm = r.get("summary")
        text = _auto_finalize_from_summary(tool_name, validated, sm) if isinstance(sm, dict) else None
        if text:
            parts.append(text)
            prefixes = _fallback_variables(sm)
            shown += [f for f in facts if f.get("kind") == "fact" and f.get("call") == ci
                      and any(str(f["variable"]).startswith(pf) for pf in prefixes)]
    sources = "; ".join(f"{t}(" + ", ".join(f"{k}={v}" for k, v in (a or {}).items()) + ")" for t, a in executed_calls)
    answer = "\n\n".join(parts) + f"\n\nSource: {sources}"
    trace["rendered_facts"] = [{k: f.get(k) for k in ("id", "variable", "value", "unit", "time", "call", "tool")} for f in shown]
    trace["rendered_numbers"] = _rendered_numbers(facts, [f["id"] for f in shown], tool_results)
    _tadd(trace, "output_validation_ms", t0)
    AgentChatTurn.objects.create(session=session, role="assistant", content=answer)
    AgentAction.objects.create(session=session, action_type="final", ok=True, result_summary="router_deterministic_answer")
    trace["final"] = True
    trace["auto_final_reason"] = "router_deterministic_answer"
    return Response({"answer": answer, "trace": trace, "session_id": session.id}, status=200)
