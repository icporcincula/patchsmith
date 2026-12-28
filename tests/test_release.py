"""The desktop test target can lag development, but must match a release tag."""

import json
import os
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ("plugin.json", ".codex-plugin/plugin.json", ".claude-plugin/plugin.json")


def test_release_identity():
    versions = {
        name: json.loads((ROOT / name).read_text(encoding="utf-8"))["version"]
        for name in MANIFESTS
    }
    version = versions["plugin.json"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", version)
    assert set(versions.values()) == {version}, versions

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    target = re.search(r"Desktop test target: `(v[^\s`]+)`", readme)
    assert target, "Name the desktop test tag above the install commands"
    tag = target[1]
    assert (
        f"[Experimental release](https://github.com/icporcincula/patchsmith/releases/tag/{tag})"
        in readme
    )
    instructions = readme.split("### Codex desktop beta")[1].split("### Claude Code")[0]
    assert instructions.index(target[0]) < instructions.index("git clone")
    assert re.findall(r"^git clone --branch (\S+)", instructions, re.M) == [tag]
    assert re.findall(r"^git switch --detach (\S+)", instructions, re.M) == [tag]
    blocks = re.findall(r"```sh\n(.*?)```", instructions, re.S)
    assert len(blocks) == 2
    for block in blocks:
        commands = block.splitlines()
        assert "git rev-parse --short HEAD" in commands
        assert "codex plugin add patchsmith@patchsmith-local --json" in commands

    # Claude Code rejects a bare "." as a marketplace source.
    claude = readme.split("### Claude Code")[1].split("### Hermes")[0]
    assert re.findall(r"^claude plugin marketplace add (.+)$", readme, re.M) == ["./"]
    assert "claude plugin install patchsmith@patchsmith-local" in claude
    row = rf"^\| (?:`main`, unreleased|`v{re.escape(version)}`) \| `{re.escape(version)}` \| `{re.escape(version)}` \|$"
    assert re.search(row, claude, re.M), "Show the current manifest version in the README version table"

    release = os.environ.get("PATCHSMITH_RELEASE_TAG")
    if os.environ.get("GITHUB_REF_TYPE") == "tag":
        release = os.environ["GITHUB_REF_NAME"]
    if release:
        assert release == f"v{version}", versions
        assert tag == release, "Update the desktop instructions before publishing"
