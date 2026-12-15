import os

import pytest

from patchsmith_plugin import aider_backend, patches, loop
from test_loop import invoke, test_command
from test_proposals import snapshot, apply


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("PS_EDITOR", "aider")
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "proposals")
    monkeypatch.setattr(loop.LocalModel, "complete", lambda *args: ({"content": "reply"}, {}))


def fake(monkeypatch, edits):
    monkeypatch.setattr(aider_backend, "worker", lambda req: edits if "response" in req else "prompt")


def run(repo, files=None, command=None):
    return invoke(repo, "http://localhost:8096/v1", mode="propose", files=files, test_command=command)


def test_verified_and_guarded(repo, monkeypatch):
    fake(monkeypatch, [["app.py", "value = 2\n"]])
    before = snapshot(repo)
    result = run(repo, ["app.py"], test_command("-B", "-c", "import app; assert app.value == 2"))
    assert result["verification"]["outcome"] == "passed", result
    assert result["attribution"]["harness"] == "aider-whole"
    assert result["turns"] == 1 and snapshot(repo) == before
    assert apply(result)["applied"] and not apply(result)["applied"]


@pytest.mark.parametrize("files", [None, ["../outside"], ["test_app.py"], [".env"], ["absent.py"]])
def test_refuses_targets(repo, monkeypatch, files):
    monkeypatch.setattr(aider_backend, "worker", lambda req: pytest.fail("worker started"))
    assert not run(repo, files)["patch_path"]


@pytest.mark.parametrize("edits", [[], [["app.py", "value = 1\n"]],
                                   [["app.py", "x"], ["test_app.py", "x"]], [["../escape", "x"]]])
def test_no_artifact(repo, monkeypatch, edits):
    fake(monkeypatch, edits)
    before = snapshot(repo)
    assert not run(repo, ["app.py"])["patch_path"]
    assert snapshot(repo) == before


def test_failing_check(repo, monkeypatch):
    fake(monkeypatch, [["app.py", "value = 2\n"]])
    result = run(repo, ["app.py"], test_command("-c", "raise SystemExit(1)"))
    assert not result["patch_path"] and result["reason"] == "tests_failed"


@pytest.mark.skipif(not os.getenv("PS_AIDER_PYTHON"), reason="optional Aider environment")
def test_real_parser(repo, monkeypatch):
    reply = "Edit\napp.py\n~~~python\nvalue = 2\n~~~\n"
    params = {"fence": ["~~~", "~~~"]}
    assert aider_backend.worker({**params, "response": reply}) == [["app.py", "value = 2\n"]]
    with pytest.raises(ValueError, match="Incomplete"):
        aider_backend.worker({**params, "response": reply[:-4]})
    monkeypatch.setattr(loop.LocalModel, "complete", lambda *args: ({"content": reply.replace("~~~", "```")}, {}))
    assert run(repo, ["app.py"])["patch_path"]
