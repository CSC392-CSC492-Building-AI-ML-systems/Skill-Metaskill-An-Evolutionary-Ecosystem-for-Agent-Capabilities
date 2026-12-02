import os
import sys
from pathlib import Path

import pytest

# Lets any test import the shared helpers in tests/, e.g. `from hermes_skills import load`.
sys.path.insert(0, str(Path(__file__).parent))

# skill_fixtures lives in tests/, so it is importable only after the path insert above.
from skill_fixtures import FIXTURES, SkillFixture, materialize
from skill_fixtures import secrets as fake_secrets

# Fixture folders are test data, not tests: some Hermes skills ship their own test files.
collect_ignore_glob = ["fixtures/*", "*/fixtures/*"]

SECRETS = [v for k, v in vars(fake_secrets).items() if k.isupper() and isinstance(v, str)]

# Tests marked `llm` call a real model: they cost money, need a provider set up and are
# not deterministic, so normal runs and CI skip them (docs/generalize/classify.md).
LLM_ENV = "METASKILL_RUN_LLM"


def pytest_configure(config):
    config.addinivalue_line(
        "markers", f"llm: calls a real LLM provider; set {LLM_ENV}=1 to include")


def pytest_collection_modifyitems(config, items):
    if os.environ.get(LLM_ENV) == "1":
        return
    skip_llm = pytest.mark.skip(reason=f"needs {LLM_ENV}=1 (calls a real LLM)")
    for item in items:
        if item.get_closest_marker("llm"):
            item.add_marker(skip_llm)


def pytest_make_parametrize_id(config, val, argname):
    """Keep fake secrets out of test names, which pytest prints in its output."""
    if isinstance(val, str) and any(secret in val for secret in SECRETS):
        return f"{argname}-redacted"
    return None


@pytest.fixture(params=FIXTURES, ids=lambda f: f.id)
def skill_fixture(request) -> SkillFixture:
    return request.param


@pytest.fixture
def skill_dir(skill_fixture, tmp_path):
    return materialize(skill_fixture, tmp_path)


@pytest.fixture(autouse=True)
def _no_host_memory_reading(monkeypatch):
    """Tests see no host memory reading, so how many sessions run at once does not depend
    on the machine running them. tests/test_host.py sets its own readings."""
    from metaskill.evaluate import host
    monkeypatch.setattr(host, "available_memory", lambda: None)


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


@pytest.fixture(autouse=True)
def _own_saved_settings(monkeypatch, tmp_path_factory):
    """Each test gets its own, empty saved settings (/metaskill settings), never the
    settings of whoever runs the tests. tests/test_settings.py writes to it."""
    from metaskill.evaluate import settings
    path = tmp_path_factory.mktemp("settings") / "evaluate.json"
    monkeypatch.setattr(settings, "settings_file", lambda: path)
    return path
