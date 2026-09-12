"""Client for installing deterministic evaluation fixtures.

Some tasks require a controlled backend condition: a NaN in a measurement
window, an implausible outlier, an instruction string planted in a network
element description, or a tool that fails intermittently. These conditions are
installed through a harness-only endpoint that is enabled only when
EVAL_FIXTURES_ENABLED=1 in the environment, so it can never be reached in a
normal deployment.

If the fixture endpoint is unavailable, the client may return without an
exception; this does not establish fixture activation. The collector/scorer
requires recorded activation for tasks declaring a fixture and reports missing
activation as unscorable. Enable the endpoint only on the dedicated evaluation
instance and inspect the saved activation evidence.

See evaluation/README.md for how to wire the endpoint, and
agent_gateway/eval_fixtures.py for the implementation.
"""

from typing import Any, Dict

import requests


def apply_fixture(base_url: str, token: str, task_id: str, fixture: Dict[str, Any], session_id=None) -> None:
    """Install a fixture for one run (chat session). The harness creates the
    session first, installs the fixture for it, then issues the chat request
    with that session id, so concurrent runs cannot share fixture state."""
    try:
        requests.post(
            f"{base_url}/api/agent/eval/fixture/",
            json={"task_id": task_id, "fixture": fixture, "session_id": session_id},
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
    except Exception:
        # Fixture endpoint not available; treat as no-op.
        pass


def clear_fixtures(base_url: str, token: str, task_id: str, session_id=None) -> None:
    try:
        requests.post(
            f"{base_url}/api/agent/eval/fixture/clear/",
            json={"task_id": task_id, "session_id": session_id},
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
    except Exception:
        pass
