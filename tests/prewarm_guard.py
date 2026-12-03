"""The autouse fixture that fails a test leaving a prewarmed HermesAgent open. In a module of
its own, so conftest.py imports it and tests/test_prewarm_guard.py can run it in a pytester
session of its own."""

import pytest


@pytest.fixture(autouse=True)
def _prewarmed_agents_closed(monkeypatch):
    """A test that prewarms a HermesAgent must close it (HermesAgent.close), as evaluate does,
    or cancel it.

    Otherwise the agent's filler thread goes on starting warm Hermes children during the
    tests after it, each inheriting the environment at that moment. One started while a test
    had HOME in a temporary folder made a real Hermes set itself up there and rewrite the
    user's `hermes` launcher to point at that folder's Python; `hermes` broke once pytest
    deleted it.

    Decided from each agent this test prewarmed, not from threads: whether a filler thread
    is still alive depends on timing (without Hermes installed, as on CI, it exits at once;
    a closed agent's thread may still be inside a lookup), and a thread left by an earlier
    test is not this test's. A leaked agent is closed here, so it starts nothing more."""
    from metaskill.evaluate.hermes_agent import HermesAgent

    prewarmed: list[HermesAgent] = []
    prewarm = HermesAgent.prewarm

    def recording(self, sessions):
        # By identity, once: evaluate and each runner call prewarm the same agent, and
        # HermesAgent is a dataclass, so == would merge two agents with the same settings.
        if not any(agent is self for agent in prewarmed):
            prewarmed.append(self)
        return prewarm(self, sessions)

    monkeypatch.setattr(HermesAgent, "prewarm", recording)
    yield
    leaked = [a for a in prewarmed if a._target > 0 and not a._cancelled]
    for agent in leaked:
        agent.close()
    if leaked:
        pytest.fail(f"the test left {len(leaked)} prewarmed HermesAgent(s) open: close "
                    "each one (agent.close(), in a finally) so it starts no more warm "
                    "Hermes children", pytrace=False)
