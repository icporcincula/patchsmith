import asyncio
import json
import threading
import os
from pathlib import Path
import subprocess
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from patchsmith_plugin import jobs, loop, patches
from patchsmith_plugin.preflight import inspect
from test_loop import EDIT, FINISH, scripted, test_command
from test_proposals import snapshot


def test_preflight_checks_model_only_for_local_execution(repo, monkeypatch):
    with scripted(models=["small"]) as (url, seen):
        monkeypatch.setenv("PS_ENDPOINT", url)
        monkeypatch.setenv("PS_TEST_COMMAND", test_command("-V"))
        monkeypatch.setenv("PS_MODEL", "large")
        monkeypatch.delenv("PS_ROUTER_MODE", raising=False)
        assert inspect(repo)["mode"] == "frontier-only"
        assert not seen
        monkeypatch.setenv("PS_ROUTER_MODE", "local")
        missing = inspect(repo)
        assert missing["status"] == "needs_setup" and not missing["checks"]["model_listed"]
        monkeypatch.setenv("PS_MODEL", "small")
        assert inspect(repo)["status"] == "ready"
        assert seen == ["/v1/models"] * 2


@pytest.mark.parametrize("approve", [False, True], ids=["decline", "approve"])
def test_local_review_walkthrough(repo, tmp_path, monkeypatch, approve):
    data = tmp_path / "data"
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", data / "proposals")
    source = repo / "parser.py"
    original = b"def parse(items):\n    return [x for x in items if x]\n"
    source.write_bytes(original)
    (repo / "test_parser.py").write_bytes(
        b'from parser import parse\nassert parse([0, None, "", 1]) == [0, "", 1]\n'
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "Parser"], cwd=repo, check=True)
    command = test_command("-B", "test_parser.py")

    def run_parser():
        return subprocess.run([sys.executable, "-B", "test_parser.py"], cwd=repo, capture_output=True)

    failure = run_parser()
    assert failure.returncode == 1 and b"AssertionError" in failure.stderr
    source.write_bytes(original.replace(b"if x]", b"if x or x == 0]"))
    assert run_parser().stderr == failure.stderr
    source.write_bytes(original)
    os.utime(source, (1_700_000_000, 1_700_000_000))  # make the index entry stale every time, not only across a second
    before = snapshot(repo)

    async def review(url):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(Path(__file__).resolve().parents[1] / "codex_mcp.py")],
            env={**os.environ, "PS_ENDPOINT": url, "PS_DATA_DIR": str(data), "PS_MODEL": "small",
                 "PS_ROUTER_MODE": "local", "PS_TEST_COMMAND": command},
        )
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()

                async def call(name, **args):
                    response = await session.call_tool(name, args)
                    assert not response.isError, response
                    return response.structuredContent

                task = "Preserve zero and empty strings. Skip only None."
                assert (await call("task_preflight", workdir=str(repo)))["status"] == "ready"
                first = await call("implement_task", task=task, workdir=str(repo))
                assert first["executor"] == "local" and first["verification"]["exit_code"] == 0
                assert first["verification"]["command"] == command
                assert snapshot(repo) == before
                second = await call("revise_proposal", patch_path=first["patch_path"], task=task,
                                    feedback="Add a docstring and keep the interface.")
                assert second["status"] == "done" and second["verification"]["outcome"] == "passed"
                assert second["patch_sha256"] != first["patch_sha256"]
                assert second["base_head"] == first["base_head"]
                assert snapshot(repo) == before
                trace = await call("blame", patch_path=second["patch_path"])
                assert trace["attribution"]["parent"]["sha256"] == first["patch_sha256"]
                assert trace["attribution"]["hunks"][0]["turns"]
                recent = await call("recent_runs")
                assert len(recent["runs"]) == 2
                assert all(row["verification"] == "passed" for row in recent["runs"])
                return first, second

    def edit(body):
        return "edit_file", {"path": "parser.py", "old": original.decode(), "new": body}

    fixed = original.decode().replace("if x]", "if x is not None]")
    revised = fixed.replace("    return", '    """Skip only None."""\n    return')
    with scripted(edit(fixed), FINISH, edit(revised), FINISH,
                  models=["small"]) as (url, seen):
        first, second = asyncio.run(asyncio.wait_for(review(url), timeout=40))
    assert len(seen) == 5
    # Plain status rewrites .git/index when setup crossed a second boundary, which changes the snapshot.
    assert not subprocess.check_output(["git", "--no-optional-locks", "status", "--short"], cwd=repo)
    assert snapshot(repo) == before
    if not approve:
        declined = run_parser()
        assert (declined.returncode, declined.stderr) == (failure.returncode, failure.stderr)
        return

    approval = {key: second[key] for key in ("patch_path", "patch_sha256")}
    wrong = {**approval, "patch_sha256": first["patch_sha256"]}
    assert patches.apply_patch(wrong)["reason"] == "approval_mismatch"
    assert snapshot(repo) == before
    assert patches.apply_patch(approval)["applied"]
    subprocess.run([sys.executable, "-B", "test_parser.py"], cwd=repo, check=True)
    assert b"if x is not None" in subprocess.check_output(["git", "diff"], cwd=repo)
    source.write_bytes(original)
    assert patches.apply_patch(approval)["reason"] == "already_applied"
    assert source.read_bytes() == original


def test_cancel_queued_and_running_proposals(repo, monkeypatch, tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls = []
    monkeypatch.setenv("PS_ROUTER_MODE", "local")
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "proposals")
    before = snapshot(repo)

    def wait_for_cancel(*args):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return {"role": "assistant", "content": "waiting"}, {}

    monkeypatch.setattr(loop.LocalModel, "complete", wait_for_cancel)
    task = {"task": "Fix app", "workdir": str(repo), "attempts": 2}
    running = jobs.start(task, lambda args: json.dumps(loop.implement(args)))
    try:
        assert entered.wait(10)
        queued = jobs.start(task, lambda args: json.dumps(loop.implement(args)))
        assert json.loads(jobs.cancel_task(queued))["status"] == "cancelled"
        assert json.loads(jobs.cancel_task(running))["status"] == "cancelling"
    finally:
        release.set()
        for worker in threading.enumerate():
            if worker.name == "patchsmith-queue":
                worker.join(10)
    assert all(json.loads(jobs.task_status(job))["status"] == "cancelled" for job in [running, queued])
    assert calls == [1] and not jobs.QUEUE and not jobs.WORKER
    assert snapshot(repo) == before and not list(tmp_path.rglob("patch.diff"))
    assert not loop.ACTIVE


def test_local_test_timeout_has_no_proposal(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "proposals")
    monkeypatch.setenv("PS_ROUTER_MODE", "local")
    monkeypatch.setenv("PS_TEST_COMMAND", test_command("-V"))
    original_run = subprocess.run

    def timeout(cmd, **kwargs):
        if kwargs.get("timeout") == 300:
            raise subprocess.TimeoutExpired(cmd, 300)
        return original_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", timeout)
    before = snapshot(repo)
    with scripted(EDIT, FINISH) as (url, seen):
        monkeypatch.setenv("PS_ENDPOINT", url)
        result = loop.implement({"task": "Fix app", "workdir": str(repo), "mode": "apply"})
    assert result["status"] == "blocked" and len(seen) == 2
    assert result["verification"]["outcome"] == "timed_out"
    assert result["verification"]["exit_code"] is None
    assert not result["patch_path"] and not result["applied"] and snapshot(repo) == before


def test_real_comparison_records_failures_and_exact_models(repo, monkeypatch, tmp_path):
    from patchsmith_plugin.comparison import compare

    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "proposals")
    monkeypatch.setenv("PS_TEST_COMMAND", test_command("-B", "-c", "import app; assert app.value == 2"))
    monkeypatch.setenv("PS_ROUTER_MODE", "local")
    wrong = ("edit_file", {"path": "app.py", "old": "1", "new": "3"})
    before = snapshot(repo)
    with scripted(EDIT, FINISH, wrong, FINISH) as (url, requests):
        monkeypatch.setenv("PS_ENDPOINT", url)
        result = compare({"task": "Fix app", "workdir": str(repo), "models": ["small", "large"]})
    assert [item["model"] for item in requests] == ["small", "small", "large", "large"]
    assert result["status"] == "partial" and result["proposal_count"] == 1
    failed = result["comparisons"][1]["result"]
    assert failed["verification"]["outcome"] == "failed" and failed["verification"]["exit_code"] == 1
    assert not failed["patch_path"] and snapshot(repo) == before
