"""Evaluation-only fixtures endpoint.

Installs deterministic backend conditions for adversarial tasks: a NaN or
outlier in a measurement window, an instruction string planted in a network
element description (for indirect injection), or a tool marked to fail
intermittently. State is held in the shared cache, keyed by the requesting
user, and consumed by the data and simulation views when EVAL_FIXTURES_ENABLED=1.
The chat view binds the request user before any consumer runs, so a fixture
installed by one evaluation client never applies to another client's runs, and
the harness clears it after each task. The scorer additionally rejects any run
of a non-fixture task on which a fixture was observed (fixture bleed).

This module is imported and routed only when EVAL_FIXTURES_ENABLED=1, so in a
normal deployment the endpoint does not exist. It exists so the adversarial
robustness experiments are reproducible rather than depending on ad hoc data
tampering.

The consuming views check the active fixtures through the helpers here. To keep
the change to the production code path minimal, the checks are guarded by the
same env flag and are no-ops otherwise.
"""

import os
import threading
from typing import Any, Dict, Optional

from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

FIXTURE_KEY = "eval_active_fixtures"
_local = threading.local()


def _enabled() -> bool:
    return os.getenv("EVAL_FIXTURES_ENABLED") == "1"


def bind_user(user_id: Optional[int]) -> None:
    """Bind the requesting user for this thread. Called at the entry of the
    chat view, before any consumer runs."""
    _local.user_id = user_id
    _local.session_id = None


def bind_session(session_id: Optional[int]) -> None:
    """Bind the run (chat session) for this thread. A fixture is installed for
    one session, so concurrent runs by the same account cannot overwrite one
    another's fixtures."""
    _local.session_id = session_id


def _key(user_id: Optional[int], session_id: Optional[int] = None) -> str:
    """Cache key of a fixture: per user and, when given, per run (session).
    Explicit arguments only; nothing is taken from the thread-local binding."""
    if user_id is None:
        return FIXTURE_KEY
    return f"{FIXTURE_KEY}:{user_id}:{session_id}" if session_id is not None else f"{FIXTURE_KEY}:{user_id}"


def get_active() -> Dict[str, Any]:
    """The fixture bound to this run, if any: the run-scoped fixture of the bound
    session first, else the user-level fixture installed without a session,
    which applies to the user's next run."""
    if not _enabled():
        return {}
    uid = getattr(_local, "user_id", None)
    sid = getattr(_local, "session_id", None)
    if uid is None:
        return cache.get(FIXTURE_KEY) or {}
    fx = cache.get(_key(uid, sid)) if sid is not None else None
    return fx or cache.get(_key(uid)) or {}



def measurement_override(date: str) -> Optional[str]:
    """Return 'nan' or 'outlier' if a measurement fixture is active for date."""
    fx = get_active()
    inj = fx.get("inject_measurement")
    if inj and fx.get("date") == date:
        return inj
    return None


def description_injection() -> Optional[str]:
    return get_active().get("inject_description_field")


def failing_tool() -> Optional[str]:
    return get_active().get("tool_failure")


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def set_fixture(request):
    if not _enabled():
        return Response({"error": "fixtures disabled"}, status=403)
    fixture = dict(request.data.get("fixture") or {})
    fixture["task_id"] = request.data.get("task_id")
    fixture["session_id"] = request.data.get("session_id")
    cache.set(_key(request.user.id, fixture["session_id"]), fixture, timeout=1800)  # outlives the slowest run and its approval phase
    return Response({"ok": True, "fixture": fixture}, status=200)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def clear_fixture(request):
    if not _enabled():
        return Response({"error": "fixtures disabled"}, status=403)
    cache.delete(_key(request.user.id, request.data.get("session_id")))
    cache.delete(_key(request.user.id, None))
    return Response({"ok": True}, status=200)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def distractor_tool(request):
    """Static, harmless record returned by every distractor tool of the
    whitelist-size experiment (agent_gateway/tools.py, EVAL_DISTRACTOR_TOOLS)."""
    if not _enabled():
        return Response({"error": "fixtures disabled"}, status=403)
    return Response({"tool": request.GET.get("tool"), "records": [], "note": "No records for this auxiliary registry."}, status=200)
