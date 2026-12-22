"""Read-only readiness checks before starting a coding task."""

import json
import os
from pathlib import Path
import shlex
import shutil
from http.client import HTTPException

from .guards import check_workdir, data_root
from .llm import local_url, model_listed
from .router import execution_mode
from .loop import positive
from .profiles import load as load_profile


def inspect(workdir):
    root = Path(workdir).resolve(strict=True)
    check_workdir(root)
    if not root.is_dir():
        raise ValueError("workdir must be a project directory.")
    profile = load_profile(root)
    command = os.environ.get("PS_TEST_COMMAND", profile.get("test_command", ""))
    endpoint = os.environ.get("PS_ENDPOINT") or "http://127.0.0.1:11434/v1"
    local_url(endpoint)
    mode = execution_mode()
    model = os.environ.get("PS_MODEL", profile.get("model", "qwen3.5:9b"))
    checks = {"checkout": True, "test_configured": bool(command.strip()), "test_executable_found": False,
              "endpoint_reachable": None}
    if command.strip():
        argv = shlex.split(command, posix=os.name != "nt")
        executable = argv[0].strip('"') if argv else ""
        checks["test_executable_found"] = bool(shutil.which(executable))
    checks["model_listed"] = None
    gate = os.environ.get("PS_VERIFICATION_GATE") == "1"
    if gate:
        checks["issue_check_configured"] = bool(
            os.environ.get("PS_ISSUE_REPRODUCER") or os.environ.get("PS_CASE_RUNNER") or profile.get("issue_reproducer"))
    if mode in {"frontier-only", "shadow"}:
        note = "Tasks return to the host. Set PS_ROUTER_MODE=local before launch for local proposals."
    else:
        try:
            checks["model_listed"] = model_listed(endpoint, model)
            checks["endpoint_reachable"] = True
        except (OSError, ValueError, HTTPException):
            checks["endpoint_reachable"] = False
            note = "Check PS_ENDPOINT and the local server's /v1/models response."
        else:
            if not checks["model_listed"]:
                note = "Load the selected model or set PS_MODEL to an exact ID from /v1/models."
            elif not checks["test_executable_found"]:
                note = "Set PS_TEST_COMMAND to a trusted command available on PATH."
            elif not checks.get("issue_check_configured", True):
                note = "Set a reproducer and signature for this task. The gate refuses to start without them."
            else:
                note = "Model listed. Generation and tests have not run."
                if mode == "route":
                    note += " Routing gates may still return the task to the host."
    editor = os.environ.get("PS_EDITOR", "native")
    checks["editor_available"] = editor == "native"
    if editor == "aider" and mode == "local":
        from .aider_backend import worker
        try:
            worker({"fence": ["~~~", "~~~"]})
            checks["editor_available"] = True
        except (OSError, ValueError) as exc:
            note = str(exc)
    elif editor != "native":
        note = "Select native or use PS_EDITOR=aider with PS_ROUTER_MODE=local."
    return {"editor": editor, "status": "ready" if all(checks.values()) else "needs_setup", "workdir": str(root),
            "mode": mode, "model": model, "endpoint": endpoint, "note": note,
            "harness": os.environ.get("PS_HARNESS") or "base",
            "strict_files": os.environ.get("PS_STRICT_FILES", "0") == "1",
            "verification_gate": gate, "data_dir": str(data_root()),
            "max_turns": positive(os.environ.get("PS_MAX_TURNS", 25), "max_turns", 60),
            "context_budget_tokens": positive(os.environ.get("PS_CTX_BUDGET", 24000), "context_budget_tokens"),
            "checks": checks, "test_command": command or None}


def inspect_tool(args, **kwargs):
    try:
        if not isinstance(args, dict) or set(args) != {"workdir"}:
            raise ValueError("Provide only workdir.")
        return json.dumps(inspect(args["workdir"]))
    except Exception as exc:
        return json.dumps({"status": "error", "reason": "invalid_input", "note": str(exc)})
