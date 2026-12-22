"""Fail-closed reproducer checks, the pytest regression runner and startup settings. No model."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from patchsmith_plugin import loop, settings
from patchsmith_plugin.tools import Session
from test_loop import EDIT, FINISH, scripted, test_command

ROOT = Path(__file__).resolve().parents[1]
PASS = test_command("-B", "-c", "pass")


class Client:
    model = "scripted"


def failing(message):
    return test_command("-B", "-c", f"import app; assert app.value == 2, '{message}'")


@pytest.mark.parametrize("command,signature,tests", [
    (None, "", PASS), (PASS, "", PASS), (test_command("-B", "-c", "raise SystemExit(3)"), "", PASS),
    (failing("dropped"), "another reason", PASS), (failing("dropped"), "dropped", ""),
])
def test_invalid_reproducer_spends_no_model_turn(repo, tmp_path, monkeypatch, command, signature, tests):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")
    monkeypatch.delenv("PS_ISSUE_REPRODUCER", raising=False)
    if command:
        monkeypatch.setenv("PS_ISSUE_REPRODUCER", command)
    monkeypatch.setenv("PS_ISSUE_SIGNATURE", signature)
    monkeypatch.setattr(loop, "run_loop", lambda *a: pytest.fail("the model was called"))
    result = loop.execute(Session(repo, tests), Client(), "Fix", 2, 1000, False, log_dir=tmp_path)
    assert result["status"] in {"blocked", "error"} and result["turns"] == 0


def test_signature_match_allows_a_verified_repair(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PS_VERIFICATION_GATE", "1")

    def finish(session, *args):
        session.write_file("app.py", "value = 2\n")
        return "done", None, "Done"

    monkeypatch.setattr(loop, "run_loop", finish)
    result = loop.execute(Session(repo, PASS), Client(), "Fix", 2, 1000, False, log_dir=tmp_path,
                          issue=(failing("dropped"), "dropped"))
    assert result["status"] == "done"
    assert result["gate"] == {"baseline_exit": 1, "signature_required": True, "issue_exit": 0, "tests_exit": 0}


@pytest.mark.parametrize("body,code", [
    ("def test_a():\n    import app\n    assert app.value == 2, 'dropped'\n", 1),
    ("def test_a():\n    import app\n    assert app.value == 1\n", 0),
    ("import absent_module\ndef test_a():\n    assert False\n", 3),
    ("def test_a(absent_fixture):\n    assert False\n", 3),
    ("import pytest\n@pytest.mark.skip\ndef test_a(): pass\n", 3),
    ("import pytest\n@pytest.mark.xfail\ndef test_a(): assert False\n", 3),
    ("import pytest\ndef test_b(): pass\ndef test_a(): pytest.skip('x')\n", 3),
    ("value = 1\n", 3),
])
def test_regression_runner_exit_codes(repo, tmp_path, body, code):
    # Checkout configuration must not influence the check.
    (repo / "conftest.py").write_text("raise RuntimeError('loaded')\n")
    (repo / "pytest.ini").write_text("[pytest]\naddopts = --bad-option\n")
    check = tmp_path / "outside" / "test_issue.py"
    check.parent.mkdir()
    check.write_text(body)
    run = subprocess.run([sys.executable, "-B", str(ROOT / "regression_check.py"), str(check)],
                         cwd=repo, capture_output=True, text=True)
    assert run.returncode == code, run.stdout + run.stderr
    if code == 1:
        assert "REGRESSION test_a: AssertionError: dropped" in run.stdout
        assert "import app" not in run.stdout


def test_regression_runner_lists_no_parent_folders(repo, tmp_path):
    # A sibling deleted during a parent listing used to fail collection of a valid check.
    check = tmp_path / "outside" / "test_issue.py"
    check.parent.mkdir()
    check.write_text("def test_a(): pass\n")
    script = ("import os, sys; real = os.scandir; seen = []\n"
              "os.scandir = lambda path='.': (seen.append(os.path.abspath(path)), real(path))[1]\n"
              "sys.path.insert(0, sys.argv[1]); import regression_check\n"
              "assert regression_check.main(sys.argv[2:]) == 0\n"
              "parents = {str(p) for p in __import__('pathlib').Path(sys.argv[2]).resolve().parents[1:]}\n"
              "assert not parents & set(seen), seen\n")
    run = subprocess.run([sys.executable, "-B", "-c", script, str(ROOT), str(check)], cwd=repo, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr


def test_regression_runner_refuses_a_file_inside_the_checkout(repo):
    (repo / "test_inside.py").write_text("def test_a(): assert False\n")
    run = subprocess.run([sys.executable, "-B", str(ROOT / "regression_check.py"), "test_inside.py"],
                         cwd=repo, capture_output=True, text=True)
    assert run.returncode == 3 and "outside" in run.stdout


def test_settings_fill_only_unset_names(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"PS_HARNESS": "v5", "PS_MODEL": "a"}))
    env = {"PS_DATA_DIR": str(tmp_path), "PS_MODEL": "b"}
    settings.apply(env)
    assert env["PS_HARNESS"] == "v5" and env["PS_MODEL"] == "b"


@pytest.mark.parametrize("text", ["[]", "{", '{"PS_HARNESS": 5}', '{"PS_HARNESS": ""}',
                                  '{"PS_TEST_COMMAND": "x"}', '{"PS_ISSUE_REPRODUCER": "x"}', '{"PATH": "x"}'])
def test_bad_settings_stop_startup(tmp_path, text):
    (tmp_path / "settings.json").write_text(text)
    with pytest.raises(ValueError):
        settings.apply({"PS_DATA_DIR": str(tmp_path)})


def test_both_hosts_forward_strict_files_and_signature():
    codex = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["patchsmith"]["env_vars"]
    claude = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())["mcpServers"]["patchsmith"]["env"]
    for name in ("PS_STRICT_FILES", "PS_ISSUE_SIGNATURE"):
        assert name in codex and claude[name] == "${" + name + ":-}"


@pytest.mark.parametrize("expected,status", [(2, "done"), (3, "blocked")])
def test_stdio_server_uses_settings_and_project_profile(repo, tmp_path, expected, status):
    """No PS_* variable except storage, as in a desktop app; the check lives outside the checkout."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    data = tmp_path / "data"
    data.mkdir()
    check = tmp_path / "test_issue.py"
    check.write_text(f"import app\ndef test_value():\n    assert app.value == {expected}, 'canary-7431'\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PS_")} | {"PS_DATA_DIR": str(data)}
    subprocess.run([sys.executable, "-B", str(ROOT / "profile_cli.py"), str(repo), "--test-command", PASS,
                    "--issue-reproducer", f"{Path(sys.executable).as_posix()} -B {(ROOT / 'regression_check.py').as_posix()} {check.as_posix()}",
                    "--issue-signature", "canary-7431"], env=env, check=True, capture_output=True)

    async def call(endpoint):
        (data / "settings.json").write_text(json.dumps({
            "PS_ROUTER_MODE": "local", "PS_ENDPOINT": endpoint, "PS_MODEL": "e67-qwen4", "PS_HARNESS": "v5",
            "PS_EDITOR": "native", "PS_MAX_TURNS": "30", "PS_CTX_BUDGET": "30000", "PS_STRICT_FILES": "1",
            "PS_VERIFICATION_GATE": "1", "PS_VERIFICATION_RECOVERY": "0"}))
        params = StdioServerParameters(command=sys.executable, args=["-B", str(ROOT / "codex_mcp.py")], env=env)
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                return (await session.call_tool("implement_task", {
                    "task": "Set the value.", "workdir": str(repo), "files": ["app.py"]})).structuredContent

    with scripted(EDIT, FINISH) as (endpoint, seen):
        result = asyncio.run(asyncio.wait_for(call(endpoint), timeout=60))
    assert result["status"] == status, result
    assert (result["patch_path"] is None) == (status == "blocked")
    assert result["gate"]["baseline_exit"] == 1 and result["gate"]["issue_exit"] == (0 if status == "done" else 1)
    assert "canary-7431" not in json.dumps([r for r in seen if isinstance(r, dict)])
    assert (repo / "app.py").read_bytes() == b"value = 1\n"
