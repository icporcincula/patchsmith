import os

import pytest

from patchsmith_plugin import loop, preflight
from patchsmith_plugin.preflight import inspect
from test_loop import scripted, test_command


def test_preflight_reports_missing_setup(repo, monkeypatch):
    monkeypatch.delenv("PS_TEST_COMMAND", raising=False)
    monkeypatch.setenv("PS_ENDPOINT", "http://127.0.0.1:1/v1")
    result = inspect(repo)
    assert result["status"] == "needs_setup"
    assert not result["checks"]["test_configured"]
    assert not result["checks"]["endpoint_reachable"]


LONG = "x" * 8001
RUNNER = {"PS_CASE_RUNNER": "python run.py", "PS_CASE_CONTRACT": "text in, text out"}
CHECK = {"PS_ISSUE_REPRODUCER": "python check.py"}
PROFILE = {"issue_reproducer": "python check.py", "issue_signature": "AssertionError: x"}


@pytest.fixture
def gated(repo, monkeypatch):
    """Preflight and one real gated task with the same settings and a scripted model."""
    for name in (*RUNNER, *CHECK, "PS_ISSUE_SIGNATURE", "PS_CASE_VERIFY", "PS_CASE_ATTEMPTS", "PS_EDITOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PS_ROUTER_MODE", "local")
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_MODEL", "small")
    monkeypatch.setenv("PS_TEST_COMMAND", test_command("-V"))

    def look(env, profile):
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        for module in (preflight, loop):
            monkeypatch.setattr(module, "load_profile", lambda root: profile)
        with scripted(models=["small"]) as (url, _):
            monkeypatch.setenv("PS_ENDPOINT", url)
            return inspect(repo)

    return look


@pytest.mark.parametrize("env,profile,reason", [
    ({}, {}, "Set a reproducer"),
    ({"PS_CASE_RUNNER": "python run.py"}, {}, "PS_CASE_CONTRACT"),
    ({**RUNNER, "PS_CASE_CONTRACT": " \n"}, {}, "PS_CASE_CONTRACT"),
    ({**RUNNER, "PS_CASE_CONTRACT": LONG}, {}, "8001 characters; the limit is 8000"),
    ({**RUNNER, "PS_CASE_VERIFY": "yes"}, {}, "PS_CASE_VERIFY"),
    ({**RUNNER, "PS_CASE_ATTEMPTS": "4"}, {}, "PS_CASE_ATTEMPTS"),
    ({**RUNNER, **CHECK}, {}, "Choose either"),
    ({}, {"issue_reproducer": "python check.py"}, "issue_signature"),
    ({"PS_ISSUE_REPRODUCER": ""}, PROFILE, "hides the project profile"),
    ({"PS_CASE_RUNNER": " "}, PROFILE, "hides the project profile"),
], ids=["nothing", "no-contract", "blank-contract", "long-contract", "bad-verify", "bad-attempts", "both",
        "no-signature", "empty-reproducer-hides-profile", "blank-runner-hides-profile"])
def test_preflight_agrees_with_gate_refusals(repo, gated, env, profile, reason):
    result = gated(env, profile)
    assert (result["status"], result["checks"]["issue_check_configured"]) == ("needs_setup", False)
    assert reason in result["note"]
    # The gate must refuse the same settings before any model request.
    with scripted() as (url, seen):
        os.environ["PS_ENDPOINT"] = url  # restored by the fixture's monkeypatch
        try:
            refused = loop.implement_local({"task": "Fix app", "workdir": str(repo), "mode": "apply"})
        except ValueError as exc:
            refused = {"status": "error", "note": str(exc), "turns": 0}
    assert refused["status"] in {"blocked", "error"} and not refused["turns"] and not seen


@pytest.mark.parametrize("env,profile", [
    (CHECK, {}), (RUNNER, {}), ({**RUNNER, "PS_CASE_CONTRACT": "x" * 8000}, {}), ({}, PROFILE),
    (CHECK, {"issue_reproducer": "python old.py"}), ({**CHECK, "PS_CASE_RUNNER": ""}, {}),
], ids=["reproducer", "runner", "longest-contract", "profile", "environment-wins", "empty-runner"])
def test_preflight_accepts_working_gate_settings(gated, env, profile):
    result = gated(env, profile)
    assert (result["status"], result["checks"]["issue_check_configured"]) == ("ready", True), result["note"]


def test_preflight_ignores_issue_settings_with_the_gate_off(gated, monkeypatch):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "0")
    result = gated({}, {"issue_reproducer": "python check.py"})
    assert result["status"] == "ready" and "issue_check_configured" not in result["checks"]
