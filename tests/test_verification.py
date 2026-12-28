import pytest

from patchsmith_plugin import loop
from patchsmith_plugin.tools import Session
from test_loop import test_command


class Client:
    model = "scripted"


def test_verification_distinguishes_unconfigured_and_passed(repo, tmp_path, monkeypatch):
    def finish(session, client, task, turns, budget, log, result, runtime=None):
        session.write_file("app.py", "value = 2\n")
        return "done", None, "Edited."

    monkeypatch.setattr(loop, "run_loop", finish)
    unverified = loop.execute(Session(repo, ""), Client(), "Edit", 2, 1000, False, log_dir=tmp_path)
    assert unverified["verification"]["outcome"] == "not_configured"
    assert unverified["status"] == "done"
    (repo / "app.py").write_text("value = 1\n")
    command = test_command("-B", "-c", "import app; assert app.value == 2")
    verified = loop.execute(Session(repo, command), Client(), "Edit", 2, 1000, False, log_dir=tmp_path)
    assert verified["verification"]["outcome"] == "passed"
    assert verified["verification"]["test_output"].startswith("exit 0")


def test_gate_rejects_empty_and_unconfigured(repo, tmp_path, monkeypatch):
    monkeypatch.setenv('PS_VERIFICATION_GATE', '1')
    monkeypatch.setattr(loop, 'run_loop', lambda *args: ('done', None, 'Done'))
    failing = test_command('-B', '-c', 'import app; assert app.value == 2')
    monkeypatch.setenv('PS_ISSUE_REPRODUCER', failing)
    result = loop.execute(Session(repo, failing), Client(), 'Edit', 2, 1000, False, log_dir=tmp_path)
    assert result['status'] == 'blocked'
    assert result['reason'] == 'empty_patch'
    monkeypatch.delenv('PS_ISSUE_REPRODUCER')

    def edit(session, *args):
        session.write_file('app.py', 'value = 2\n')
        return 'done', None, 'Edited'
    monkeypatch.setattr(loop, 'run_loop', edit)
    result = loop.execute(Session(repo, ''), Client(), 'Edit', 2, 1000, False, log_dir=tmp_path)
    assert result['status'] == 'blocked'
    assert result['reason'] == 'unverified'


@pytest.mark.parametrize('finish_reason', [None, 'auto_finish'])
@pytest.mark.parametrize('kind', ['missing', 'green', 'repair', 'stale', 'empty', 'infra'])
def test_resolution_gate(repo, tmp_path, monkeypatch, finish_reason, kind):
    monkeypatch.setenv('PS_VERIFICATION_GATE', '1')
    repro = test_command('-B', '-c', 'import app; assert app.value == 2')
    if kind != 'missing':
        monkeypatch.setenv('PS_ISSUE_REPRODUCER', test_command('-B', '-c', 'pass') if kind == 'green' else
                           test_command('-B', '-c', 'raise SystemExit(2)') if kind == 'infra' else repro)
    else:
        monkeypatch.delenv('PS_ISSUE_REPRODUCER', raising=False)
    def finish(session, *args):
        if kind != 'empty':
            session.write_file('app.py', 'value = 2\n')
            session.run_tests()
            if kind == 'stale':
                session.write_file('app.py', 'value = 3\n')
        return 'done', finish_reason, 'Done'
    monkeypatch.setattr(loop, 'run_loop', finish)
    result = loop.execute(Session(repo, repro), Client(), 'Fix', 2, 1000, False, log_dir=tmp_path)
    assert (result['status'] == 'done') == (kind == 'repair')


def test_gate_restores_tests_even_when_probe_mutates_them(repo, tmp_path, monkeypatch):
    target = repo / "test_original.py"
    target.write_bytes(b"# original")
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 2"))

    def finish(session, *args):
        session.write_file("app.py", "value = 2\n")
        return "done", None, "Edited"

    monkeypatch.setattr(loop, "run_loop", finish)
    command = test_command("-B", "-c", "open('test_original.py', 'w').write('changed')")
    result = loop.execute(Session(repo, command), Client(), "Fix", 2, 1000, False, log_dir=tmp_path)
    assert result["reason"] == "test_files_modified"
    assert target.read_bytes() == b"# original"
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


def test_gate_rejects_unresolved_issue_despite_green_suite(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 2"))

    def finish(session, *args):
        session.write_file("app.py", "value = 3\n")
        session.run_tests()
        return "done", "auto_finish", "Green"

    monkeypatch.setattr(loop, "run_loop", finish)
    command = test_command("-B", "-c", "pass")
    result = loop.execute(Session(repo, command), Client(), "Fix", 2, 1000, False, log_dir=tmp_path)
    assert result["reason"] == "unverified"
    assert result["verification"]["outcome"] == "inconclusive"


@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("expected", [2, 3])
def test_gate_scripted_completion(repo, monkeypatch, automatic, expected):
    from test_loop import EDIT, FINISH, STATUS, TEST, invoke, scripted

    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", f"import app; assert app.value == {expected}"))
    steps = (EDIT, TEST, STATUS) if automatic else (EDIT, FINISH)
    with scripted(*(steps + ((FINISH,) if expected == 3 else ()))) as (url, _):
        result = invoke(repo, url, test_command=test_command("-B", "-c", "pass"))
    if expected == 2:
        assert result["status"] == "done"
        assert result.get("reason") == ("auto_finish" if automatic else None)
    else:
        assert result["status"] == "blocked"
        assert result["reason"] == "unverified"
        assert (repo / "app.py").read_bytes() == b"value = 1\n"


@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("correct", [True, False])
def test_bounded_gate_recovery(repo, monkeypatch, automatic, correct):
    from test_loop import EDIT, FINISH, STATUS, TEST, invoke, scripted
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 3"))
    monkeypatch.setenv("PS_VERIFICATION_RECOVERY", "1")
    completion = (TEST, STATUS) if automatic else (FINISH,)
    repair = ("edit_file", {"path": "app.py", "old": "2", "new": "3"})
    steps = (EDIT, *completion, *((repair,) if correct else ()), FINISH)
    with scripted(*steps) as (url, seen):
        result = invoke(repo, url, test_command=test_command("-B", "-c", "pass"), max_turns=10)
    assert (result["status"] == "done") == correct
    requests = [r for r in seen if isinstance(r, dict)]
    assert any("Completion verification failed" in str(r["messages"]) for r in requests)
    assert len(result["attempt_history"]) == 1
    assert result["turns"] == len(steps)


@pytest.mark.parametrize("limit", ["turns", "tokens"])
def test_gate_does_not_reset_exhausted_budget(repo, tmp_path, monkeypatch, limit):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_VERIFICATION_RECOVERY", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 3"))
    monkeypatch.setenv("PS_BUDGET_MODE", "cumulative")
    calls = []
    def finish(session, client, task, turns, budget, log, result, runtime=None):
        calls.append(task)
        session.write_file("app.py", "value = 2\n")
        result[limit if limit == "turns" else "tokens_est"] = 2 if limit == "turns" else 1000
        return "done", None, "Done"
    monkeypatch.setattr(loop, "run_loop", finish)
    result = loop.execute(Session(repo, test_command("-B", "-c", "pass")),
                          Client(), "Fix", 2, 1000, False, log_dir=tmp_path, attempts=3)
    assert result["status"] == "blocked"
    assert len(calls) == 1
    assert len(result["attempt_history"]) == 1


def test_recovery_keeps_live_context_and_turns(repo, monkeypatch):
    from test_loop import EDIT, FINISH, invoke, scripted

    monkeypatch.setenv("PS_HARNESS", "v5")
    monkeypatch.setenv("PS_CTX_MODE", "model")
    monkeypatch.setenv("PS_BUDGET_MODE", "context")
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_VERIFICATION_RECOVERY", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 3"))
    original = loop.run_loop
    contexts = []

    def run(*args):
        result = original(*args)
        contexts.append(args[0]._gate_resume[3])
        args[6]["tokens_est"] += 30001
        return result

    monkeypatch.setattr(loop, "run_loop", run)
    repair = ("edit_file", {"path": "app.py", "old": "2", "new": "3"})
    with scripted(EDIT, FINISH, repair, FINISH) as (url, _):
        result = invoke(repo, url, test_command=test_command("-B", "-c", "pass"),
                        max_turns=4, context_budget_tokens=30000)
    assert result["status"] == "done"
    assert result["turns"] == 4
    assert contexts[0] is contexts[1]
    assert sorted(contexts[0].turns) == [1, 2, 3, 4]


def test_explicit_finish_closes_native_tool_history(repo, tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("PS_HARNESS", "v5")
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_CTX_MODE", "model")
    class NativeClient:
        model = "scripted"
        url = "http://localhost/v1"
        def complete(self, messages, tools, cap):
            return {"role": "assistant", "tool_calls": [
                {"id": "finish", "type": "function", "function": {
                    "name": "finish", "arguments": json.dumps({"status": "done", "note": "Done"})}},
                {"id": "late", "type": "function", "function": {
                    "name": "edit_file", "arguments": json.dumps({"path": "app.py", "old": "1", "new": "9"})}}
            ]}, {}
    session = Session(repo, "")
    result = {"turns": 0, "tokens_est": 0}
    with (tmp_path / "history.jsonl").open("w") as log:
        assert loop.run_loop(session, NativeClient(), "Fix", 2, 30000, log, result)[0] == "done"
    messages, _, _, ctx = session._gate_resume
    assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == ["finish", "late"]
    assert 1 in ctx.turns
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


@pytest.mark.parametrize("value", [None, "0", "false", "", "invalid", "true", " 1", "01"])
def test_disabled_recovery_blocks(repo, monkeypatch, value):
    from test_loop import EDIT, FINISH, invoke, scripted
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    if value is None:
        monkeypatch.delenv("PS_VERIFICATION_RECOVERY", raising=False)
    else:
        monkeypatch.setenv("PS_VERIFICATION_RECOVERY", value)
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 3"))
    with scripted(EDIT, FINISH) as (url, seen):
        result = invoke(repo, url, test_command=test_command("-B", "-c", "pass"), max_turns=10)
    assert result["status"] == "blocked"
    assert result["turns"] == 2
    assert not any("Completion verification failed" in str(r) for r in seen)


def test_recovery_is_forwarded_by_codex_manifest():
    import json
    from pathlib import Path

    manifest = json.loads((Path(__file__).resolve().parents[1] / ".mcp.json").read_text())
    assert "PS_VERIFICATION_RECOVERY" in manifest["mcpServers"]["patchsmith"]["env_vars"]


def test_recovery_is_forwarded_by_claude_manifest():
    import json
    from pathlib import Path

    manifest = json.loads((Path(__file__).resolve().parents[1] / ".claude-plugin/plugin.json").read_text())
    assert manifest["mcpServers"]["patchsmith"]["env"]["PS_VERIFICATION_RECOVERY"] == "${PS_VERIFICATION_RECOVERY:-}"


@pytest.mark.parametrize("value,suite,expected", [
    (3, "pass", ["issue check (PS_ISSUE_REPRODUCER) still fails", "tests (PS_TEST_COMMAND) passed"]),
    (2, "raise SystemExit(1)", ["issue check (PS_ISSUE_REPRODUCER) passed", "tests (PS_TEST_COMMAND) failed (exit 1)"]),
    (3, "raise SystemExit(1)", ["issue check (PS_ISSUE_REPRODUCER) still fails", "tests (PS_TEST_COMMAND) failed (exit 1)"]),
], ids=["issue", "tests", "both"])
def test_refusal_names_the_failed_check_without_quoting_it(repo, tmp_path, monkeypatch, value, suite, expected):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command(
        "-B", "-c", "import app; assert app.value == 2, 'canary-7731'"))

    def finish(session, *args):
        session.write_file("app.py", f"value = {value}\n")
        return "done", None, "Edited"

    monkeypatch.setattr(loop, "run_loop", finish)
    result = loop.execute(Session(repo, test_command("-B", "-c", suite)), Client(), "Fix", 2, 1000, False,
                          log_dir=tmp_path)
    assert (result["status"], result["reason"]) == ("blocked", "unverified")
    assert all(text in result["note"] for text in expected), result["note"]
    assert "canary-7731" not in result["note"] and "canary-7731" not in str(result["handback"])
    assert "check that refused" in result["handback"]["suggested_next"]


@pytest.mark.parametrize("tests,reproducer,missing,present", [
    ("", True, "PS_TEST_COMMAND", "PS_ISSUE_REPRODUCER"), ("-V", False, "PS_ISSUE_REPRODUCER", "PS_TEST_COMMAND"),
])
def test_refusal_names_the_missing_setting(repo, tmp_path, monkeypatch, tests, reproducer, missing, present):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.delenv("PS_CASE_RUNNER", raising=False)
    monkeypatch.setenv("PS_ISSUE_REPRODUCER", test_command("-V") if reproducer else "")
    result = loop.execute(Session(repo, test_command(tests) if tests else ""), Client(), "Fix", 2, 1000, False,
                          log_dir=tmp_path)
    assert missing in result["note"] and present not in result["note"] and result["turns"] == 0
