# Keep zero, drop None

![Replay of the parser bug, two reviewed diffs and a clean checkout](codex-replay.gif)

This 19-second replay uses the diffs, hashes and test outcomes from a headless Codex app-server session on Windows. The captions summarize the interaction. It covers one file and one test. The recording predates the empty-string assertion below and did not cover the Desktop UI.

For [issue #4](https://github.com/icporcincula/patchsmith/issues/4), follow the [pinned install and upgrade instructions](../README.md#codex-desktop-beta) first. Record the plugin checkout SHA and whether you reinstalled. Leave experimental verification off.

## Try it in a disposable Git project

With Git and Python 3.12 available, run these commands in PowerShell. Use a new directory outside the plugin checkout.

```powershell
git init patchsmith-parser
cd patchsmith-parser
@'
def parse(items):
    return [x for x in items if x]
'@ | Set-Content parser.py -Encoding ascii
@'
import unittest
from parser import parse

class TestParse(unittest.TestCase):
    def test_values(self):
        self.assertEqual(parse([0, None, "", 1]), [0, "", 1])
'@ | Set-Content test_parser.py -Encoding ascii
git add parser.py test_parser.py
git commit -m "Reproduce dropped zero"
python -B -m unittest -q
```

Expect a failure because the parser returns only `[1]`. A partial fix such as `if x or x == 0` returns `[0, 1]` and still fails because it drops the empty string.

Before opening Codex, record the starting state. The snapshot holds the `git status --short` output and a SHA-256 of each file's raw bytes. It is saved beside the project so it does not show up in the status.

```powershell
function Save-Snapshot($Path) {
    $status = @(git status --short)
    $hashes = @(Get-ChildItem -File -Recurse | Sort-Object FullName | ForEach-Object {
        $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
        "$hash  $(Resolve-Path -LiteralPath $_.FullName -Relative)"
    })
    $status + $hashes | Set-Content $Path -Encoding utf8
}
Save-Snapshot ../patchsmith-before.txt
git status --short
```

Status should be empty in this new project. If you reuse a disposable project, existing changes or untracked files may appear. That is fine, because the later check compares against this snapshot. Hidden files are not hashed. Do not edit the project yourself until the last check.

Start your local model. The recorded setup used Qwen4-35B-A3B NVFP4 on Basalt v0.7.0. The model ID is a server alias. Check your own server's IDs before launching Codex.

```powershell
$env:PS_ROUTER_MODE = "local"
$env:PS_ENDPOINT = "http://127.0.0.1:8096/v1"
$env:PS_MODEL = "e67-qwen4"
$env:PS_HARNESS = "v5"
$env:PS_MAX_TURNS = "30"
$env:PS_CTX_BUDGET = "30000"
$env:PS_TEST_COMMAND = "python -B -m unittest -q"
(Invoke-RestMethod "$env:PS_ENDPOINT/models").data
```

Launch a fresh Codex process with that environment. Open the parser project and ask:

> Run Patchsmith task_preflight. If ready, use implement_task to change only parser.py so parse skips only None. Preserve zero and empty strings. Keep the signature and list comprehension. Show the complete diff, test result and hash. Do not apply anything.

The recorded proposal `e33e24e3d2c4` passed the test in the isolated checkout. Ask for a revision:

> Use revise_proposal with the same task and saved path. Add a docstring explaining which values are skipped. Show the entire new diff and verification. Leave my checkout unchanged.

```diff
 def parse(items):
-    return [x for x in items if x]
+    """Return items, skipping only None values."""
+    return [x for x in items if x is not None]
```

The revision `68660ea21ebc` also passed. Hashes here are abbreviated for display. Your output may differ. Decline both proposals without applying either. In the disposable parser project, run the commands below. If you opened a new PowerShell window, paste the `Save-Snapshot` function again first.

```powershell
Save-Snapshot ../patchsmith-after.txt
Compare-Object (Get-Content ../patchsmith-before.txt) (Get-Content ../patchsmith-after.txt)
git status --short
python -B -m unittest -q
```

Expect no output from `Compare-Object`, the same status as before (empty in a new project) and the original assertion failure with `[1]`.

If only a hash differs, the file's bytes changed even though its status did not. Line endings are one cause: with `core.autocrlf` set to `true` or `input`, a file can be modified and then restored by Git with different line endings, leaving a clean status. Use `Get-FileHash` for this check, because `git hash-object <file>` can apply the same conversion and hide the change. An existing untracked file also stays `??` when its contents change.

Report whether the snapshots matched, the status before and after, and the test result in [issue #4](https://github.com/icporcincula/patchsmith/issues/4) along with your OS and Codex Desktop version. Approval is a separate decision on the full reviewed diff.

For a model-free check from the plugin repository, install `requirements-dev.txt` and run `python -B -m pytest tests/test_local_review.py -q`. That walkthrough uses scripted responses.
