"""tests/prewarm_guard.py: the fixture fails only the test that leaves a prewarmed HermesAgent
open, whatever its filler thread is doing. Each case runs in a pytester session with the
fixture, and no real Hermes: the agents point at a missing or a slow fake `hermes`."""

pytest_plugins = ["pytester"]

TESTS = """
import time
from metaskill.evaluate.hermes_agent import HermesAgent


def test_left_open(tmp_path):
    agent = HermesAgent(hermes=str(tmp_path / "missing"))
    agent.prewarm(2)
    agent.prewarm(2)  # the same agent twice, as evaluate and the runner do


def test_after_a_leak(tmp_path):
    time.sleep(0.2)


def test_closed_during_a_slow_lookup(tmp_path):
    slow = tmp_path / "hermes"
    slow.write_text("#!/bin/sh\\nsleep 2\\n")
    slow.chmod(0o755)
    agent = HermesAgent(hermes=str(slow))
    try:
        agent.prewarm(2)
        time.sleep(0.3)  # its filler is waiting on the slow launcher
    finally:
        agent.close()


def test_cancelled(tmp_path):
    agent = HermesAgent(hermes=str(tmp_path / "missing"))
    agent.prewarm(1)
    agent.cancel()


def test_two_open_agents_with_the_same_settings(tmp_path):
    for _ in range(2):
        HermesAgent(hermes=str(tmp_path / "missing")).prewarm(1)
"""


def test_only_a_test_that_leaves_an_agent_open_fails(pytester):
    pytester.makeconftest("from prewarm_guard import _prewarmed_agents_closed  # noqa: F401\n")
    pytester.makepyfile(test_cases=TESTS)
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=5, errors=2)
    errors = {line.split("::")[-1].split(" ")[0] for line in result.outlines if line.startswith("ERROR")}
    assert errors == {"test_left_open", "test_two_open_agents_with_the_same_settings"}
    result.stdout.fnmatch_lines(["*left 1 prewarmed HermesAgent(s) open*",
                                 "*left 2 prewarmed HermesAgent(s) open*"], consecutive=False)
