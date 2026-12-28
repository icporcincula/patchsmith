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

Launch a fresh Codex process from that PowerShell window. Codex opened from the Start menu does not see these variables, so use [saved settings](#start-codex-from-the-start-menu) instead.

Before you send the first prompt:

- **Folder trust.** Desktop may ask "Trust this folder?" when you add the project. It warns that ChatGPT can read, edit and run files there. Check that the path is your disposable project, then choose **Trust folder**, or **Cancel** if it is not. Trusting the folder does not approve a patch.
- **Approvals.** To confirm actions yourself, check that the permission control under the message box does not say **Approve for me**. In that mode Codex reviews approval requests for you.

Open the parser project and ask:

> This is a proposal-only demo and I will decline the patches. Do not apply anything or suggest applying it. Run Patchsmith task_preflight. If ready, use implement_task to change only parser.py so parse skips only None. Preserve zero and empty strings. Keep the signature and list comprehension. Show the complete diff, test result and hash.

The recorded proposal `e33e24e3d2c4` passed the test in the isolated checkout. Ask for a revision:

> Use revise_proposal with the same task and saved path. Add a docstring explaining which values are skipped. Show the entire new diff and verification. Leave my checkout unchanged. This is still proposal-only.

```diff
 def parse(items):
-    return [x for x in items if x]
+    """Return items, skipping only None values."""
+    return [x for x in items if x is not None]
```

The revision `68660ea21ebc` also passed. Hashes here are abbreviated for display. Your output may differ. The proposal-only wording was added after the recording and has not been tested in Desktop.

### Decline both proposals

There is no Decline button for a Patchsmith proposal. Type the decision and send it:

> I decline both proposals. Do not apply either patch and do not change any file.

Desktop may show grey text in the empty message box, such as "Apply the revised patch...", with "Press Tab to accept". **Do not press Tab.** This is Desktop's own prediction of your next message. Patchsmith does not write it and cannot turn it off. Tab only copies the text into the message box. Nothing is applied unless you send it, but a sent message counts as your request to apply. If you pressed Tab, clear the box. To stop predictions, turn off **Show predictions** in Desktop's General settings.

### Check that nothing changed

In the disposable parser project, run the commands below. If you opened a new PowerShell window, paste the `Save-Snapshot` function again first.

```powershell
Save-Snapshot ../patchsmith-after.txt
Compare-Object (Get-Content ../patchsmith-before.txt) (Get-Content ../patchsmith-after.txt)
git status --short
python -B -m unittest -q
```

Expect no output from `Compare-Object`, the same status as before (empty in a new project) and the original assertion failure with `[1]`.

If only a hash differs, the file's bytes changed even though its status did not. Line endings are one cause: with `core.autocrlf` set to `true` or `input`, a file can be modified and then restored by Git with different line endings, leaving a clean status. Use `Get-FileHash` for this check, because `git hash-object <file>` can apply the same conversion and hide the change. An existing untracked file also stays `??` when its contents change.

Report whether the snapshots matched, the status before and after, and the test result in [issue #4](https://github.com/icporcincula/patchsmith/issues/4) along with your OS and Codex Desktop version. Approval is a separate decision on the full reviewed diff.

## Start Codex from the Start menu

Patchsmith reads defaults from `settings.json` in its data folder, `~/.patchsmith` unless you set `PS_DATA_DIR`. For the setup above, the file contains:

```json
{
  "PS_ROUTER_MODE": "local",
  "PS_ENDPOINT": "http://127.0.0.1:8096/v1",
  "PS_MODEL": "e67-qwen4",
  "PS_HARNESS": "v5",
  "PS_MAX_TURNS": "30",
  "PS_CTX_BUDGET": "30000"
}
```

Back up an existing file before changing it. Test commands are not allowed there. Save one for this project instead, from the plugin checkout:

```powershell
$env:PS_DATA_DIR = "$HOME\.patchsmith"
python -B profile_cli.py C:\path\patchsmith-parser --test-command "python -B -m unittest -q"
```

If your saved settings turn on the [verification gate](verification-gate.md), preflight reports `needs_setup` until the profile also has an issue check. For this project, add `--issue-reproducer "python -B -m unittest -q" --issue-signature "AssertionError"`. For issue #4, leave the gate off.

Quit Codex completely, including its tray icon, before you reopen it. Settings are read when Patchsmith starts. Afterwards, remove the project's entry from `~/.patchsmith/profiles.json`.

## What has been checked in Desktop

One local run on 28 December 2026 used Desktop 26.1218.6710.0 on Windows with alpha.3. Both proposals passed and were declined. The two project files had the same hashes before and after, and nothing was applied. After the revision, Desktop predicted "Apply the revised patch", which was not accepted. Codex was in **Approve for me** mode.

This was a scripted check on the project's own PC, not an independent test. A Start menu launch with manual approvals has not been tested. The saved settings above were checked with the real local model through the MCP server, without Desktop. Independent reports are still needed in [issue #4](https://github.com/icporcincula/patchsmith/issues/4).

After alpha.3, `main` also tells the host to stop after a proposal-only request or a decline, without offering to apply. This is guidance for the assistant. It does not control Desktop's predictions, and you can still ask Codex to apply a patch you reviewed.

For a model-free check from the plugin repository, install `requirements-dev.txt` and run `python -B -m pytest tests/test_local_review.py -q`. That walkthrough uses scripted responses.
