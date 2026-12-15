from patchsmith_plugin import comparison, loop


def test_two_models_get_separate_proposal_runs(repo, monkeypatch):
    calls = []
    monkeypatch.setattr(loop, "implement", lambda args: calls.append(args) or {"status": "done", "patch_path": args["model"] + ".diff"})
    result = comparison.compare({"task": "Fix app", "workdir": str(repo), "models": ["small", "large"]})
    assert [item["model"] for item in result["comparisons"]] == ["small", "large"]
    assert [item["result"]["patch_path"] for item in result["comparisons"]] == ["small.diff", "large.diff"]
    assert all(call["mode"] == "propose" for call in calls)
    assert result["status"] == "done" and result["proposal_count"] == 2


def test_second_failure_preserves_first_proposal(repo, monkeypatch):
    def run(args):
        if args["model"] == "large":
            raise TimeoutError("model timed out")
        return {"status": "done", "patch_path": "first.diff"}

    monkeypatch.setattr(loop, "implement", run)
    result = comparison.compare({"task": "Fix app", "workdir": str(repo), "models": ["small", "large"]})
    assert result["status"] == "partial" and result["proposal_count"] == 1
    assert result["comparisons"][0]["result"]["patch_path"] == "first.diff"
    assert result["comparisons"][1]["result"]["status"] == "error"


def test_noop_is_not_a_proposal(repo, monkeypatch):
    monkeypatch.setattr(loop, "implement", lambda args: {"status": "done", "patch_path": None})
    result = comparison.compare({"task": "Fix app", "workdir": str(repo), "models": ["a", "b"]})
    assert result["status"] == "error" and not result["proposal_count"]
