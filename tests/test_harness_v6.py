"""v6 harness: larger completion cap, and read-only tools withdrawn after a read spiral. v5 is unchanged."""
from test_loop import scripted, invoke, EDIT, FINISH, STATUS


def tool_names(request):
    return {tool["function"]["name"] for tool in request["tools"]}


def test_v5_keeps_cap_and_tools(repo, monkeypatch):
    monkeypatch.setenv("PS_HARNESS", "v5")
    with scripted(*[STATUS] * 6, FINISH) as (url, seen):
        invoke(repo, url, max_turns=7)
    assert {request["max_tokens"] for request in seen} == {2048}
    assert all("git_status" in tool_names(request) for request in seen)


def test_v6_raises_completion_cap(repo, monkeypatch):
    monkeypatch.setenv("PS_HARNESS", "v6")
    with scripted(EDIT, FINISH) as (url, seen):
        invoke(repo, url)
    assert seen[0]["max_tokens"] == 4096


def test_v6_withdraws_read_tools_after_five_reads(repo, monkeypatch):
    monkeypatch.setenv("PS_HARNESS", "v6")
    steps = [("read_file", {"path": "app.py", "start": n, "end": n}) for n in range(1, 6)]
    with scripted(*steps, EDIT, FINISH) as (url, seen):
        result = invoke(repo, url, max_turns=8)
    assert all("read_file" in tool_names(request) for request in seen[:5])
    assert "read_file" not in tool_names(seen[5])
    assert "edit_file" in tool_names(seen[5])
    assert any("Read-only tools are disabled" in str(m.get("content")) for m in seen[5]["messages"])
    assert result["status"] == "done"
    assert "read_file" in tool_names(seen[6])  # an edit restores the read tools
