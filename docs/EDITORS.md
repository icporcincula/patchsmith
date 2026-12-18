# Choose an editor and inspect a proposal

The source branch adds an optional Aider editor and a read-only `blame` tool. The tagged alpha predates both. Default routing still hands work to the host. With `PS_ROUTER_MODE=local`, the default editor is native Patchsmith.

## Try the Aider editor

Install the optional dependency in a separate Python 3.12 environment outside the checkout. With your local model running, set these variables in the environment that starts the plugin. This PowerShell example assumes an existing Basalt server and a project using unittest.

```powershell
python -m venv "$HOME/ps-aider"
$env:PS_AIDER_PYTHON = "$HOME/ps-aider/Scripts/python.exe"
& $env:PS_AIDER_PYTHON -m pip install aider-chat==0.86.2
$env:PS_ROUTER_MODE = "local"
$env:PS_ENDPOINT = "http://127.0.0.1:8096/v1"
$env:PS_MODEL = "e67-qwen4"
$env:PS_EDITOR = "aider"
$env:PS_TEST_COMMAND = "python -B -m unittest discover"
```

On Unix use the absolute path to the virtual environment's `bin/python`. Choose a trusted test command for the project. Restart the host and call `task_preflight`. Check the editor and model before requesting work.

Pass a task and the files Aider may edit to `implement_task`. Use forward slashes and canonical paths relative to the checkout. Omit `brief_model` unless you know who drafted the brief.

```json
{
  "workdir": "/absolute/path/to/project",
  "task": "In parser.py keep zero and empty strings. Skip only None.",
  "files": ["parser.py"],
  "brief_model": "pi / e67-qwen4"
}
```

The adapter uses Aider 0.86.2's whole-file prompt and edit parser. Each attempt makes one model turn through Patchsmith's local client. Only the supplied UTF-8 source files and task go into the prompt. Include acceptance criteria in the task. Large files can exhaust the context or completion budget. The helper runs in a temporary directory without Git, shell suggestions, repository discovery or Aider's own model client. It returns text to Patchsmith. This differs from running the standalone Aider CLI.

Patchsmith validates the full edit list, writes through its guarded session and runs the configured checks in the isolated copy. Missing files, protected targets, incomplete listings, out-of-scope edits, empty changes and failed checks produce no proposal. Tests execute with your permissions. Use trusted projects. Review the full saved diff before approving any application. Set `PS_EDITOR=native` for the normal tool loop, new files, repository exploration or experimental routing. The file list constrains only the Aider editor.

## Trace a change

Call `blame` with the exact `patch_path` returned by a proposal. It checks the saved diff against the manifest and reads local metadata without rerunning tests, contacting the model or applying anything.

- `brief_sha256` covers the exact UTF-8 task before harness additions. The optional brief model is caller-reported. Revisions hash the composite request, including feedback and prior diff context, and carry their parent proposal ID and patch hash.
- `implementer_model` is the requested model ID of the successful attempt. Check the endpoint, editor, harness, local executor and verification command, exit code and outcome alongside it.
- `turns` counts all attempts. Write events include the model, file and resulting SHA-256. Hunk turns refer to the successful attempt's transcript, starting at one. Failed attempts remain in the transcript.
- Hunks are numbered from one within each file. Old and new ranges count from zero with an exclusive end, including diff context. Line matching tracks surviving additions and removed original lines. Several turns can contribute to one hunk. Repeated lines and rewrites can make matching ambiguous.
- Brief references list lines and Markdown headings that literally mention the file path. An empty list means no match. Human review determines whether the brief or implementation caused an error.
- Legacy manifests return null attribution. A receipt indicates that application was reserved. It does not prove successful application or record manual changes by a host. Metadata is local and unsigned. Keep manifests and transcripts private.
