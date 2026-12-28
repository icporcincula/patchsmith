import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from test_loop import EDIT, FINISH, scripted, test_command


def test_codex_plugin_forwards_owner_storage_and_harness_settings():
    manifest = Path(__file__).resolve().parents[1] / ".mcp.json"
    config = json.loads(manifest.read_text(encoding="utf-8"))["mcpServers"]["patchsmith"]
    assert {"PS_DATA_DIR", "PS_HARNESS", "PS_EDITOR", "PS_AIDER_PYTHON"} <= set(config["env_vars"])


def test_codex_stdio_proposes_verified_patch_without_editing_checkout(repo, tmp_path):
    data = tmp_path / "codex-data"

    async def call_server(endpoint):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(Path(__file__).resolve().parents[1] / "codex_mcp.py")],
            env={
                **os.environ,
                "PS_ENDPOINT": endpoint,
                "PS_TEST_COMMAND": test_command("-B", "-c", "import app; assert app.value == 2"),
                "PS_DATA_DIR": str(data),
                "PS_ROUTER_MODE": "route", "PS_ROUTER_HTTP400_MINUTES": "0",
                "PS_ROUTER_CLEAN_MINUTES": "0", "PS_ROUTER_RAM_FLOOR_BYTES": "0",
                # Claude Code templates unset settings as empty strings.
                "PS_MODEL": "", "PS_MAX_TURNS": "", "PS_CTX_BUDGET": "", "PS_ENV_PASSTHROUGH": "",
            },
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                assert [tool.name for tool in (await session.list_tools()).tools] == ["implement_task", "blame", "recent_runs", "inspect_hardware", "task_preflight", "revise_proposal", "queue_task", "task_status", "cancel_task", "compare_models", "record_router_outcome"]
                arguments = {"task": "Make the value 2.", "workdir": str(repo), "category": "bug1"}
                refused = await session.call_tool("implement_task", {**arguments, "mode": "apply"})
                assert refused.isError
                result = await session.call_tool("implement_task", arguments)
                assert not result.isError, result
                return result.structuredContent

    with scripted(EDIT, FINISH) as (endpoint, _):
        result = asyncio.run(asyncio.wait_for(call_server(endpoint), timeout=30))

    assert result["status"] == "done", result
    assert "exit 0" in result["attempt_history"][0]["test_output"]
    assert result["applied"] is False and "+value = 2" in result["diff"]
    assert Path(result["patch_path"]).is_relative_to(data)
    assert (repo / "app.py").read_bytes() == b"value = 1\n"


def test_proposal_only_guidance_reaches_the_host_and_keeps_explicit_apply(repo, tmp_path):
    root = Path(__file__).resolve().parents[1]

    async def connect():
        params = StdioServerParameters(command=sys.executable, args=["-B", str(root / "codex_mcp.py")],
                                       env={**os.environ, "PS_DATA_DIR": str(tmp_path / "data")})
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                return (await session.initialize()).instructions

    instructions = asyncio.run(asyncio.wait_for(connect(), timeout=30))
    skill = (root / "skills/delegate/SKILL.md").read_text(encoding="utf-8")
    for text in (instructions, skill):
        assert "do not apply it, offer to apply it or suggest applying it next" in text.lower()
        assert "suggested by the host app is not approval" in text
    # The explicit path stays: approval of a concrete diff, then a separate apply.
    assert "get explicit approval before applying it separately" in instructions
    assert "Obtain approval of the concrete diff before applying it." in skill


def test_default_comparison_hands_back_without_model_calls(repo, tmp_path):
    from test_proposals import snapshot

    data = tmp_path / "data"
    before = snapshot(repo)

    async def compare(endpoint):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(Path(__file__).resolve().parents[1] / "codex_mcp.py")],
            env={**os.environ, "PS_ENDPOINT": endpoint, "PS_DATA_DIR": str(data), "PS_ROUTER_MODE": ""},
        )
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert set(tools["compare_models"].inputSchema["properties"]) == {"task", "workdir", "models", "files", "brief_model"}
                response = await session.call_tool("compare_models", {
                    "task": "Fix app", "workdir": str(repo), "models": ["a", "b"],
                })
                assert not response.isError, response
                return response.structuredContent

    with scripted() as (endpoint, seen):
        result = asyncio.run(asyncio.wait_for(compare(endpoint), timeout=30))
    assert not seen and not list(data.rglob("*.diff"))
    assert snapshot(repo) == before
    assert result["status"] == "frontier_required"
    assert result["proposal_count"] == 0
    assert all(item["result"]["status"] == "frontier_required" for item in result["comparisons"])


def test_host_editor_and_case_controls():
    root = Path(__file__).resolve().parents[1]
    codex = json.loads((root / ".mcp.json").read_text())["mcpServers"]["patchsmith"]
    claude = json.loads((root / ".claude-plugin/plugin.json").read_text())["mcpServers"]["patchsmith"]
    for key, default in {"PS_EDITOR": "native", "PS_CASE_VERIFY": "0", "PS_CASE_ATTEMPTS": "1"}.items():
        assert key in codex["env_vars"]
        assert claude["env"][key] == "${" + key + ":-" + default + "}"
