import hashlib
import json
from pathlib import Path

import pytest

from patchsmith_plugin import patches, loop
from patchsmith_plugin.attribution import blame
from test_loop import EDIT, FINISH, scripted
from test_proposals import apply, propose, snapshot
from test_retries import BLOCK


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(patches, "ARTIFACT_ROOT", tmp_path / "data")


def edit(old, new):
    return "edit_file", {"path": "app.py", "old": old, "new": new}


def test_two_hunks_and_merged_writes(repo, monkeypatch):
    (repo / "app.py").write_bytes(b"start\nsecond\n" + b"same\n" * 12 + b"last\n")
    task = "# Parser\nChange app.py.\n# Elsewhere\nLeave other/app.py alone."
    before = snapshot(repo)
    with scripted(edit("start", "first"), edit("second\n", ""), edit("last", "end"), FINISH) as (url, _):
        monkeypatch.setenv("PS_ENDPOINT", url)
        result = loop.implement_local(dict(task=task, workdir=str(repo), model="editor", brief_model="planner"))
    trace = blame(result["patch_path"])["attribution"]
    assert trace["brief_sha256"] == hashlib.sha256(task.encode()).hexdigest()
    assert trace["brief_model"] == "planner" and trace["implementer_model"] == "editor"
    assert trace["endpoint"] == url and trace["turns"] == 4
    assert [h["turns"] for h in trace["hunks"]] == [[1, 2], [3]]
    assert trace["hunks"][0]["brief_sections"] == [{"heading": "Parser", "line": 2}]
    assert len(trace["writes"]) == 3 and snapshot(repo) == before


def test_retry_tracks_only_successful_attempt(repo):
    result = propose(repo, EDIT, BLOCK, EDIT, FINISH, attempts=2, fallback_model="second")
    trace = blame(result["patch_path"])["attribution"]
    assert trace["attempt"] == 2 and trace["turns"] == 4
    assert [w["model"] for w in trace["writes"]] == ["second"]
    assert trace["brief_model"] is None and trace["hunks"][0]["turns"] == [1]
    events = [json.loads(line) for line in Path(result["transcript_path"]).read_text().splitlines()]
    assert [e["attempt"] for e in events if e.get("event") == "write"] == [1, 2]


def test_legacy_and_tamper(repo):
    result = propose(repo)
    path = result["patch_path"]
    manifest = Path(path).with_name("manifest.json")
    record = json.loads(manifest.read_text())
    del record["attribution"]
    manifest.write_text(json.dumps(record))
    assert blame(path)["attribution"] is None
    assert apply(result)["applied"] and blame(path)["application"] == "receipt_present"
    Path(path).write_bytes(b"tamper")
    with pytest.raises(patches.Refused, match="hash"):
        blame(path)
