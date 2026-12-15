import importlib.util
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from patchsmith_plugin import loop, patches, router
from test_loop import EDIT, FINISH, scripted, test_command


GOOD = {"server_up": True, "clean_seconds": 3600, "free_ram_bytes": 8 * 1024**3}


@pytest.mark.parametrize(
    "category,decision",
    [
        ("bug1", "local"),
        ("multifile", "local"),
        ("javascript", "local"),
        ("feature", "local_with_cap"),
        ("offbyone", "local_with_cap"),
        ("bug2", "frontier"),
        ("refactor", "frontier"),
        ("unknown", "frontier"),
        ("blocked", "local"),
    ],
)
def test_table(category, decision):
    assert router.decide(category, 24000, GOOD)[0] == decision


@pytest.mark.parametrize(
    "tokens,health,reason",
    [
        (24001, GOOD, "prompt_too_large"),
        (None, GOOD, "prompt_size_unknown"),
        (100, {**GOOD, "server_up": False}, "server_down"),
        (100, {**GOOD, "http400_age_seconds": 1}, "recent_http400"),
        (100, {**GOOD, "clean_seconds": 0}, "health_recovering"),
        (100, {**GOOD, "free_ram_bytes": 1}, "low_ram"),
        (100, {**GOOD, "free_ram_bytes": None}, "ram_unknown"),
    ],
)
def test_gates(tokens, health, reason):
    assert router.decide("bug1", tokens, health) == ("frontier", reason)


@pytest.fixture
def routing(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(router, "probe", lambda endpoint: dict(GOOD))
    monkeypatch.setattr(router, "data_root", lambda: tmp_path / "data")
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "proposals")
    monkeypatch.setenv("PS_ROUTER_MODE", "route")
    return {"task": "Make the value 2", "workdir": str(repo), "category": "bug1"}


def test_default_and_shadow_never_call_local(routing, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Local backend called")

    monkeypatch.delenv("PS_ROUTER_MODE")
    monkeypatch.setattr(router, "probe", forbidden)
    assert router.implement(routing, forbidden)["routing"]["reason"] == "frontier_only"
    monkeypatch.setenv("PS_ROUTER_MODE", "shadow")
    monkeypatch.setattr(router, "probe", lambda endpoint: GOOD)
    result = router.implement(routing, forbidden)
    assert result["status"] == "frontier_required"
    task_id = result["routing"]["task_id"]
    router.record_outcome(task_id, True, 3, 1.5)
    rows = [
        json.loads(s)
        for s in (router.data_root() / "router/shadow.jsonl").read_text().splitlines()
    ]
    assert len(rows) == 2 and rows[0]["decision"] == "local"
    assert rows[1]["task_id"] == task_id


def test_success_isolated(routing, monkeypatch, repo):
    with scripted(EDIT, FINISH) as (url, requests):
        monkeypatch.setenv("PS_ENDPOINT", url)
        monkeypatch.setenv(
            "PS_TEST_COMMAND", test_command("-c", "import app; assert app.value == 2")
        )
        result = loop.implement(routing)
    assert (
        result["status"] == "done" and result["verification"]["outcome"] == "passed"
    ), result
    assert requests[0]["temperature"] == 0
    assert Path(result["patch_path"]).exists()
    assert (repo / "app.py").read_text() == "value = 1\n"


@pytest.mark.parametrize(
    "category,expected", [("bug1", "frontier_required"), ("blocked", "blocked")]
)
def test_blocked_and_refusal(routing, monkeypatch, repo, category, expected):
    with scripted(EDIT, ("finish", {"status": "blocked", "note": "Cannot finish"})) as (
        url,
        _,
    ):
        monkeypatch.setenv("PS_ENDPOINT", url)
        result = loop.implement({**routing, "category": category})
    assert result["status"] == expected
    assert (repo / "app.py").read_text() == "value = 1\n"
    if expected == "frontier_required":
        assert "+value = 2" in Path(result["frontier"]["partial_diff_path"]).read_text()
        assert result["frontier"]["task"] == routing["task"]


@pytest.mark.parametrize(
    "error,reason",
    [
        (HTTPError("http://localhost", 400, "OOM", {}, None), "http400"),
        (URLError("connection reset"), "connection_error"),
    ],
)
def test_transport_escalates_once(routing, monkeypatch, error, reason):
    calls = []

    def complete(self, *args):
        calls.append(1)
        raise RuntimeError("request failed") from error

    monkeypatch.setattr(loop.LocalModel, "complete", complete)
    result = loop.implement({**routing, "attempts": 3})
    assert result["routing"]["escalation_reason"] == reason and len(calls) == 1
    assert result["status"] == "frontier_required"


def test_repeated_failure(routing, monkeypatch):
    with scripted(("run_tests", {}), EDIT, ("run_tests", {})) as (url, _):
        monkeypatch.setenv("PS_ENDPOINT", url)
        monkeypatch.setenv(
            "PS_TEST_COMMAND",
            test_command("-c", "raise AssertionError('same failure')"),
        )
        result = loop.implement(routing)
    assert result["routing"]["escalation_reason"] == "repeated_test_failure"
    assert Path(result["frontier"]["partial_diff_path"]).exists()


def test_deadline_after_response(routing, monkeypatch):
    ticks = [0]
    monkeypatch.setattr(router, "monotonic", lambda: ticks[0])

    def complete(self, *args):
        assert self.request_timeout == 60
        ticks[0] = 61
        return {"role": "assistant", "content": "late"}, {}

    monkeypatch.setattr(loop.LocalModel, "complete", complete)
    result = loop.implement({**routing, "category": "feature"})
    assert result["routing"]["escalation_reason"] == "wall_clock_cap"


def test_caps_and_failure_identity(monkeypatch):
    monkeypatch.setattr(router, "monotonic", lambda: 10)
    assert router.Runtime("feature", "x").deadline == 70
    assert router.Runtime("offbyone", "x").deadline == 72
    runtime = router.Runtime("bug1", "x")
    assert runtime.deadline is None
    runtime.test_result("exit 1\ntest_a: error A (0.1s)")
    runtime.test_result("exit 1\ntest_b: error A (0.1s)")
    with pytest.raises(router.Escalate):
        runtime.test_result("exit 1\ntest_a: error A (0.9s)")


def test_shadow_report_pending_and_fixed_bar():
    spec = importlib.util.spec_from_file_location(
        "shadow_report", Path(__file__).parents[1] / "eval/shadow_report.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = [
        {"event": "decision", "task_id": str(i), "mode": "shadow", "decision": "local"}
        for i in range(10)
    ]
    assert mod.report(rows)["local_disagreement_rate"] is None
    rows += [
        {"event": "outcome", "task_id": str(i), "passed": i != 0, "turns": 2}
        for i in range(10)
    ]
    result = mod.report(rows)
    assert result["local_disagreement_rate"] == 0.1 and not result["below_bar"]
    assert result["promotion_bar"] == router.PROMOTION_BAR
    assert result["struggle_turns"] == router.STRUGGLE_TURNS
    with pytest.raises(ValueError):
        mod.report(rows + [rows[-1]])


@pytest.mark.parametrize("category", ["bug2", "refactor", "unmeasured"])
def test_route_frontier_bucket(routing, category):
    def forbidden(*args, **kwargs):
        pytest.fail("Frontier category used local backend")

    result = router.implement({**routing, "category": category}, forbidden)
    assert result["status"] == "frontier_required"
    assert result["frontier"]["target"] == "sonnet"


def test_size_gate_uses_actual_prompt(routing):
    def forbidden(*args, **kwargs):
        pytest.fail("Oversized prompt used local")

    result = router.implement({**routing, "task": "x" * 80000}, forbidden)
    assert result["routing"]["reason"] == "prompt_too_large"


def test_invalid_mode(routing, monkeypatch):
    monkeypatch.setenv("PS_ROUTER_MODE", "guess")
    with pytest.raises(ValueError):
        loop.implement(routing)


def test_health_cooldown_and_process_restart(monkeypatch):
    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(
        router.socket, "create_connection", lambda *args, **kwargs: Socket()
    )
    monkeypatch.setattr(router, "free_ram", lambda: GOOD["free_ram_bytes"])
    monkeypatch.setattr(router, "HEALTH", {})
    clock = [1000]
    monkeypatch.setattr(router, "time", lambda: clock[0])
    endpoint = "http://localhost:1234/v1"
    assert router.decide("bug1", 1, router.probe(endpoint))[1] == "recent_http400"
    clock[0] += 301
    assert router.decide("bug1", 1, router.probe(endpoint))[0] == "local"
    router.note_failure(endpoint, "http400")
    clock[0] += 299
    assert router.decide("bug1", 1, router.probe(endpoint))[1] == "recent_http400"
    clock[0] += 2
    assert router.decide("bug1", 1, router.probe(endpoint))[0] == "local"


def test_stall_note_restarts_clean_window_without_http400(monkeypatch):
    monkeypatch.setattr(router, "HEALTH", {})
    clock = [1000]
    monkeypatch.setattr(router, "time", lambda: clock[0])
    endpoint = "http://localhost:1234/v1"
    router.note_failure(endpoint, "stall")
    state = router.HEALTH[endpoint]
    assert state["clean_since"] == 1000 and "http400" not in state


def test_protected_test_violation_never_escalates(routing, monkeypatch, repo):
    with scripted(EDIT, FINISH) as (url, _):
        monkeypatch.setenv("PS_ENDPOINT", url)
        monkeypatch.setenv(
            "PS_TEST_COMMAND",
            test_command(
                "-c", "from pathlib import Path; Path('test_app.py').write_text('bad')"
            ),
        )
        result = loop.implement(routing)
    assert result["status"] == "blocked" and result["reason"] == "test_files_modified"
    assert "frontier" not in result
    assert (repo / "test_app.py").read_bytes() == b"assert True\n"


def test_unittest_failure_survives_other_changing_failures():
    runtime = router.Runtime("bug1", "x")
    common = "FAIL: test_a (test.Contract)\n-----\nAssertionError: wrong\n"
    runtime.test_result("exit 1\n=====\n" + common + "=====\nFAIL: test_b\nerror one\n")
    with pytest.raises(router.Escalate):
        runtime.test_result(
            "exit 1\n=====\n" + common + "=====\nFAIL: test_b\nerror two\n"
        )


def test_no_runtime_escalation_in_legacy_loop(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "proposals")
    with scripted(("finish", {"status": "blocked", "note": "blocked"})) as (url, _):
        monkeypatch.setenv("PS_ENDPOINT", url)
        result = loop.implement_local({"task": "x", "workdir": str(repo)})
    assert result["status"] == "blocked" and "routing" not in result


@pytest.mark.parametrize(
    "passed,turns,seconds", [(1, 2, 3), (True, -1, 3), (True, 1, float("nan"))]
)
def test_invalid_outcomes(passed, turns, seconds):
    with pytest.raises(ValueError):
        router.record_outcome("a" * 32, passed, turns, seconds)


@pytest.mark.parametrize(
    "reason",
    [
        "test_files_modified",
        "git_state_changed",
        "rollback_failed",
        "verification_error",
    ],
)
def test_safety_failure_overrides_transport_escalation(routing, reason):
    def failed(*args, **kwargs):
        return {"status": "error", "reason": reason, "escalation_reason": "http400"}

    result = router.implement(routing, failed)
    assert result["status"] == "error" and "frontier" not in result
