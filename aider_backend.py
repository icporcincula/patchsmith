"""Aider whole-file prompts and edit parser, behind Patchsmith's local transport."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .guards import BASE_ENV
from .jobs import cancelled
from .patches import valid_name


def worker(request):
    python = Path(os.environ.get("PS_AIDER_PYTHON", sys.executable))
    if not python.is_absolute() or not python.is_file():
        raise ValueError("Set PS_AIDER_PYTHON to an absolute Python executable with aider-chat==0.86.2.")
    env = {k: os.environ[k] for k in BASE_ENV if k in os.environ}
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", LITELLM_LOCAL_MODEL_COST_MAP="True")
    with tempfile.TemporaryDirectory() as home:
        env.update(HOME=home, USERPROFILE=home)
        try:
            proc = subprocess.run([str(python), "-I", "-B", str(Path(__file__).with_name("aider_worker.py"))],
                                  input=json.dumps(request).encode(), capture_output=True, timeout=30,
                                  cwd=home, env=env, check=False)
        except subprocess.TimeoutExpired:
            raise ValueError("Aider helper timed out.") from None
    if proc.returncode:
        raise ValueError("Aider helper failed. Check PS_AIDER_PYTHON and aider-chat==0.86.2.")
    response = json.loads(proc.stdout)
    if "error" in response:
        raise ValueError(response["error"])
    return response["result"]


def run(session, client, task, budget, log, result, runtime):
    from .loop import emit, estimate, usage_count
    targets = session.targets
    if not isinstance(targets, list) or not targets:
        raise ValueError("Provide files for Aider, relative to the checkout.")
    sources = {}
    for name in targets:
        path = session.safe(valid_name(name), write=True)
        if (not path.is_file() or path.relative_to(session.root).as_posix() != name
                or path.stat().st_size > budget * 3):
            raise ValueError("Aider needs existing, canonical text files within budget.")
        sources[name] = path.read_bytes().decode("utf8")
        if "\x00" in sources[name] or sum(map(len, sources.values())) > budget * 3:
            raise ValueError("Binary or oversized input to Aider.")
    fence = "```"
    while any(fence in text for text in sources.values()):
        fence += "`"
    params = {"fence": [fence, fence]}
    system = worker(params)
    listing = "\n".join(f"{name}\n{fence}\n" + text + ("" if text.endswith("\n") else "\n") + fence
                        for name, text in sources.items())
    messages = [{"role": "system", "content": system}, {"role": "user", "content": listing + "\n\n" + task}]
    size = estimate(messages)
    remaining = budget - size - (result["tokens_est"] if os.getenv("PS_BUDGET_MODE") == "cumulative" else 0)
    if remaining < 1:
        return "blocked", "context_budget", "Aider input exceeds budget."
    emit(log, {"event": "start", "model": client.model, "endpoint": client.url, "harness": "aider-whole",
               "files": targets, "max_turns": 1, "context_budget": budget})
    if cancelled():
        return "blocked", "cancelled", "Cancelled before inference."
    result["turns"] += 1
    session.turn = 1
    emit(log, {"event": "turn", "turn": 1, "context_est": size})
    message, usage = client.complete(messages, [], min(remaining, int(os.getenv("PS_COMPLETION_CAP", "8192"))))
    emit(log, message)
    result["tokens_est"] += usage_count(usage, "total_tokens") or size + estimate(message)
    if cancelled():
        return "blocked", "cancelled", "Cancelled before editing."
    edits = worker({**params, "response": message["content"]})
    if any(name not in sources for name, _ in edits):
        return "blocked", "out_of_scope", "Aider returned a file outside the supplied list."
    for name, text in edits:
        if "\r\n" in sources[name]:
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        session.write_file(name, text)
    if not session.written:
        return "blocked", "empty_diff", "Aider returned no changes."
    return "done", None, "Aider whole-file proposal."
