from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
from threading import Thread

import pytest

from patchsmith_plugin import _handle_implement_task
import patchsmith_plugin
from patchsmith_plugin.loop import implement_local

FINISH = ("finish", {"status": "done", "note": "Implemented."})
STATUS = ("git_status", {})
EDIT = ("edit_file", {"path": "app.py", "old": "1", "new": "2"})
TEST = ("run_tests", {})
STATUS_ALT = ("git_diff", {})


@contextmanager
def scripted(*steps, models=()):
    plan = iter(steps)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            seen.append(self.path)
            body = json.dumps({"data": [{"id": name} for name in models]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(request)
            step = next(plan)
            if step is None:
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            name, args = step
            payload = {"choices": [{"message": {"role": "assistant", "tool_calls": [{
                "id": f"call-{len(seen)}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }]}}]}
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen
        finally:
            server.shutdown()
            worker.join()


def invoke(root, endpoint, *, mode="apply", **options):
    """Endpoint and test command are owner configuration, so they travel as environment."""
    command = options.pop("test_command", None)
    saved = {k: os.environ.get(k) for k in ("PS_ENDPOINT", "PS_TEST_COMMAND")}
    os.environ["PS_ENDPOINT"] = endpoint
    if command is None:
        os.environ.pop("PS_TEST_COMMAND", None)
    else:
        os.environ["PS_TEST_COMMAND"] = command
    original_implement = patchsmith_plugin.implement
    patchsmith_plugin.implement = implement_local
    try:
        args = {"task": "Make the value 2.", "workdir": str(root), **options}
        if mode is not None:
            args["mode"] = mode
        return json.loads(_handle_implement_task(args))
    finally:
        patchsmith_plugin.implement = original_implement
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_command(*args):
    words = [sys.executable, *args]
    return subprocess.list2cmdline(words) if sys.platform == "win32" else shlex.join(words)


test_command.__test__ = False


def test_finish_and_transcript(repo):
    refuse = ("write_file", {"path": "test_app.py", "content": "bad"})
    with scripted(refuse, EDIT, FINISH) as (url, requests):
        result = invoke(repo, url)
    assert result["status"] == "done"
    assert result["turns"] == 3 and result["tokens_est"] > 0
    assert result["files_changed"] == ["app.py"]
    assert "+value = 2" in result["diff"]
    assert requests[1]["messages"][-1]["content"].startswith("REFUSED:")
    log = Path(result["transcript_path"])
    assert log.parent == repo / ".patchsmith"
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert records[-1]["status"] == "done"


@pytest.mark.parametrize("keep", [False, True])
def test_turn_cap_rollback(repo, keep):
    (repo / "app.py").write_bytes(b"value = 1\n# Existing dirty edit\n")
    with scripted(EDIT) as (url, _):
        result = invoke(repo, url, max_turns=1, keep_partial=keep)
    assert (result["status"], result["reason"]) == ("blocked", "max_turns")
    assert (repo / "app.py").read_bytes() == (b"value = 2\n" if keep else b"value = 1\n") + b"# Existing dirty edit\n"
    assert result["files_changed"] == (["app.py"] if keep else [])


def test_context_cap(repo):
    with scripted() as (url, requests):
        result = invoke(repo, url, context_budget_tokens=10)
    assert result["reason"] == "context_budget" and not requests


def test_live_context_budget_mode(repo, monkeypatch):
    """The budget caps the live prompt by default; PS_BUDGET_MODE=cumulative caps total spend across turns."""
    steps = (STATUS, EDIT, FINISH)
    with scripted(*steps) as (url, _):
        total = invoke(repo, url, context_budget_tokens=60000)["tokens_est"]
    (repo / "app.py").write_bytes(b"value = 1\n")
    budget = total // 2  # below cumulative spend, above any single live prompt
    monkeypatch.setenv("PS_BUDGET_MODE", "cumulative")
    with scripted(*steps) as (url, _):
        cumulative = invoke(repo, url, context_budget_tokens=budget)
    assert cumulative["reason"] == "context_budget"
    (repo / "app.py").write_bytes(b"value = 1\n")
    monkeypatch.delenv("PS_BUDGET_MODE")
    with scripted(*steps) as (url, _):
        live = invoke(repo, url, context_budget_tokens=budget)
    assert live["status"] == "done" and live["tokens_est"] > budget
    with scripted() as (url, requests):
        assert invoke(repo, url, context_budget_tokens=10)["reason"] == "context_budget" and not requests


def test_repeat_guard(repo, monkeypatch):
    monkeypatch.delenv("PS_HARNESS", raising=False)
    with scripted(STATUS, STATUS, STATUS) as (url, _):
        result = invoke(repo, url)
    assert result["reason"] == "loop_detected" and result["turns"] == 3


def test_v5_repeat_guard_warns_once_then_stops(repo, monkeypatch):
    monkeypatch.setenv("PS_HARNESS", "v5")
    with scripted(*([STATUS] * 12)) as (url, _):
        result = invoke(repo, url, max_turns=30, context_budget_tokens=30000)
    assert result["reason"] == "loop_detected" and result["turns"] == 12


def test_auto_finish(repo):
    command = test_command("-B", "-c", "import app; assert app.value == 2")
    with scripted(TEST, EDIT, TEST, STATUS) as (url, _):
        result = invoke(repo, url, test_command=command)
    assert (result["status"], result["reason"]) == ("done", "auto_finish")
    assert "+value = 2" in result["diff"]


def test_endpoint_unreachable(repo):
    with socket.socket() as stopped:
        stopped.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{stopped.getsockname()[1]}/v1"
        result = invoke(repo, url)
    assert result["status"] == "error" and url in result["note"]


def test_connection_dropped_mid_run(repo):
    with scripted(EDIT, None) as (url, _):
        result = invoke(repo, url)
    assert result["status"] == "error" and url in result["note"]
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


def test_bad_directory_and_nonlocal_endpoint(repo):
    assert invoke(repo / "missing", "http://localhost:11434/v1")["reason"] == "invalid_input"
    result = invoke(repo, "https://8.8.8.8/v1")
    assert result["status"] == "error" and "private network" in result["note"]


def test_restores_tampered_tests(repo):
    (repo / "conftest.py").write_bytes(b"# original fixtures\n")
    command = test_command(
        "-c", "from pathlib import Path; Path('test_app.py').write_text('changed'); "
        "Path('conftest.py').unlink(); Path('service_test.go').write_text('new')",
    )
    with scripted(EDIT, TEST, FINISH) as (url, _):
        result = invoke(repo, url, test_command=command)
    assert result["reason"] == "test_files_modified"
    assert (repo / "test_app.py").read_bytes() == b"assert True\n"
    assert (repo / "conftest.py").read_bytes() == b"# original fixtures\n"
    assert not (repo / "service_test.go").exists()
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


def test_branch_change_blocks(repo):
    command = "git switch -c test-branch"
    with scripted(EDIT, TEST, FINISH) as (url, _):
        result = invoke(repo, url, test_command=command)
    assert result["reason"] == "git_state_changed"
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


def test_model_driven_context_collapse_end_to_end(repo, monkeypatch):
    """E59: the model collapses turn 1 itself; the next request carries the summary, not the original."""
    monkeypatch.setenv("PS_HARNESS", "v5")
    monkeypatch.setenv("PS_CTX_MODE", "model")
    collapse = ("collapse_events", {"start": 1, "end": 1, "summary": "SUMMARY-MARK"})
    with scripted(STATUS, STATUS_ALT, collapse, EDIT, FINISH) as (url, requests):
        result = invoke(repo, url)
    assert result["status"] == "done"
    names = {t["function"]["name"] for t in requests[0]["tools"]}
    assert {"collapse_events", "retrieve_event"} <= names
    assert "Context management" in requests[0]["messages"][0]["content"]
    after = json.dumps(requests[3]["messages"])
    assert "SUMMARY-MARK" in after and "[summary of turns 1..1]" in after
    assert "[context " in json.dumps(requests[1]["messages"])


def test_model_mode_requires_v5(repo, monkeypatch):
    monkeypatch.setenv("PS_HARNESS", "v6")
    monkeypatch.setenv("PS_CTX_MODE", "model")
    with scripted(FINISH) as (url, requests):
        result = invoke(repo, url)
    assert not requests, "the model must not be called under an invalid configuration"
    assert result["status"] != "done"
    assert "PS_CTX_MODE=model" in json.dumps(result)


def test_compaction_resets_read_repeat_counts():
    """E59 defect: after elision, re-reading a stubbed file must not count toward the loop detector."""
    from collections import Counter
    from patchsmith_plugin import loop

    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    messages += [{"role": "tool", "content": "x" * 600}] * 8
    assert loop._compact(messages, 1000, 100) is False  # below 60%: nothing stubbed
    assert loop._compact(messages, 1000, 900) is True
    assert loop._compact(messages, 1000, 900) is False  # already stubbed

    calls = Counter()
    read = ("read_file", '{"path": "app.py"}')
    edit = ("edit_file", '{"path": "app.py"}')
    calls[read], calls[edit], calls[loop.READS], calls[loop.WARNED] = 5, 2, 7, 1
    loop._forget_read_repeats(calls)
    assert read not in calls and calls[edit] == 2
    assert calls[loop.READS] == 7 and calls[loop.WARNED] == 1


def test_strict_rejects_reproducer_and_recovers(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("PS_STRICT_FILES", "1")
    monkeypatch.setenv("PS_DATA_DIR", str(tmp_path / "proposals"))
    repro = ("write_file", {"path": "reproduce_issue.py", "content": "print(1)"})
    with scripted(repro, TEST, TEST, EDIT, TEST, FINISH) as (url, seen):
        result = invoke(repo, url, mode="propose", files=["app.py"], test_command=test_command("-V"))
    assert "Outside editable files" in seen[1]["messages"][-1]["content"]
    assert "No net edit" in seen[2]["messages"][-1]["content"]
    assert result["status"] == "done" and result["files_changed"] == ["app.py"]
    assert not (repo / "reproduce_issue.py").exists()
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


def test_strict_revert_does_not_auto_finish(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("PS_STRICT_FILES", "1")
    monkeypatch.setenv("PS_DATA_DIR", str(tmp_path / "proposals"))
    undo = ("edit_file", {"path": "app.py", "old": "2", "new": "1"})
    with scripted(EDIT, undo, TEST, TEST, FINISH) as (url, seen):
        result = invoke(repo, url, mode="propose", files=["app.py"], test_command=test_command("-V"))
    assert len(seen) == 5
    assert result["status"] == "blocked" and not result.get("patch_path")


@pytest.mark.parametrize("files", [None, [], ["missing.py"], ["test_app.py"], ["../app.py"], [""]])
def test_strict_files_fail_closed(repo, files):
    from patchsmith_plugin.tools import Jail, Session
    with pytest.raises((Jail, ValueError)):
        Session(repo, "").restrict_edits(files)


def test_strict_no_tests_requires_edit(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("PS_STRICT_FILES", "1")
    monkeypatch.setenv("PS_DATA_DIR", str(tmp_path / "proposals"))
    with scripted(FINISH) as (url, _):
        result = invoke(repo, url, mode="propose", files=["app.py"])
    assert result["status"] == "blocked" and not result.get("patch_path")
