"""Bounded model orchestration and post-run verification."""

from collections import Counter
import hashlib
import json
import subprocess
import os
from pathlib import Path
import tempfile
from time import monotonic
from threading import Lock

from .ctxmgmt import CTX_BRIEF, CTX_FIELDS, CTX_SCHEMAS, ContextManager
from .guards import check_workdir
from .jobs import cancelled
from .llm import LocalModel
from .profiles import load as load_profile
from .tools import Jail, Session, TRANSCRIPTS, clip, linked

BRIEF = Path(__file__).with_name("brief.md")
DEFAULT_MODE = "propose"
ACTIVE = set()
ACTIVE_LOCK = Lock()
TOOLS = (
    ("read_file", "Read up to 400 numbered lines.", {"path": "string", "start": "integer?", "end": "integer?"}),
    ("grep", "Search visible files with a regex.", {"pattern": "string", "path": "string?"}),
    ("glob", "List visible files matching a glob.", {"pattern": "string"}),
    ("git_status", "Show working tree status.", {}),
    ("git_diff", "Show the working tree diff.", {"path": "string?"}),
    ("write_file", "Write a non-test file.", {"path": "string", "content": "string"}),
    ("edit_file", "Replace one exact, unique occurrence.", {"path": "string", "old": "string", "new": "string"}),
    ("run_tests", "Run the configured test command without extra arguments.", {}),
    ("finish", "End the task with status done or blocked and a short note.", {"status": "string", "note": "string"}),
)
TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object",
                       "properties": {key: {"type": kind.rstrip("?")} for key, kind in fields.items()},
                       "required": [key for key, kind in fields.items() if not kind.endswith("?")],
                       "additionalProperties": False},
    }}
    for name, description, fields in TOOLS
]
TOOL_FIELDS = {name: fields for name, _, fields in TOOLS}


def emit(log, value):
    log.write(json.dumps(value) + "\n")
    log.flush()


def estimate(value):
    return (len(json.dumps(value)) + 2) // 3


def usage_count(usage, field):
    value = usage.get(field)
    return value if type(value) is int and value > 0 else 0


READ_ONLY = {"read_file", "grep", "glob", "git_status", "git_diff"}
EDIT_ONLY_SCHEMAS = [s for s in TOOL_SCHEMAS if s["function"]["name"] not in READ_ONLY]
V6_READ_LIMIT = 5  # v6: consecutive read-only calls before read tools are withdrawn
V6_COMPLETION_CAP = 4096  # v6: gpt-oss tool calls were cut off mid-JSON at the 2048 cap
READS = "__consecutive_reads__"
WARNED = "__warned__"


def _digest(session, values):
    """v3 harness: content fingerprint of the target file (None-safe)."""
    try:
        return (session.root / values["path"]).read_bytes()
    except Exception:
        return b""


def dispatch(session, call, calls):
    name = call["function"]["name"]
    try:
        if name not in TOOL_FIELDS:
            raise ValueError(f"Unknown tool: {name}")
        fields = TOOL_FIELDS[name]
        values = json.loads(call["function"]["arguments"] or "{}")
        if not isinstance(values, dict) or values.keys() - fields.keys():
            raise ValueError("Expected an object with only declared arguments.")
        for key, kind in fields.items():
            if key not in values and kind.endswith("?"):
                continue
            expected = int if kind.rstrip("?") == "integer" else str
            if type(values.get(key)) is not expected:
                raise ValueError(f"{key} must be {kind.rstrip('?')}.")
        signature = name, json.dumps(values, sort_keys=True)
        calls[signature] += 1
        harness = os.environ.get("PS_HARNESS")
        v3 = harness in ("v3", "v4", "v5", "v6")
        v2 = harness in ("v2", "v3", "v4", "v5", "v6")
        if calls[signature] >= (6 if v2 else 3):
            if harness in ("v5", "v6") and not calls[WARNED]:
                calls[WARNED] = 1  # v5: one last-chance redirect before blocking
                calls[signature] = 0
                return ("STOP: you keep repeating the same call. Do something different now: "
                        "make an edit_file/write_file change to the implementation file, or call finish."), False
            return "Repeated tool call without progress.", True
        reading = name in READ_ONLY
        if v3 and reading:
            calls[READS] += 1
            if calls[READS] >= 18:
                return "Too many consecutive read-only calls without an edit.", True
        before = session.written.copy()
        digest = _digest(session, values) if v3 and name in ("edit_file", "write_file") else None
        output = getattr(session, name)(**values)
        if digest is not None and _digest(session, values) == digest:
            return ("ERROR: that call left the file unchanged (no-op). Your change is not applied; "
                    "re-read the relevant lines and make a different edit, or run_tests."), False
        if v2 and calls[signature] >= 3:
            output += (f"\n[Note: this exact call has now run {calls[signature]} times with no file change. "
                       "The result is the same. Edit a file, try a different call, or call finish.]")
        if v3 and reading and calls[READS] in (8, 12, 16):
            output += (f"\n[Note: {calls[READS]} read-only calls in a row with no edit. You have enough context. "
                       "Make your best edit to the implementation file now, then run_tests. "
                       "Do not read more files.]")
        if name == "run_tests":
            session.last_test = output
            calls[READS] = 0
        if v3 and digest is not None:
            calls.clear()  # content really changed
        elif session.written != before:
            calls.clear()
        return output, False
    except Jail as exc:
        return f"REFUSED: {exc}", False
    except Exception as exc:
        return f"ERROR: {exc}", False


def _file_listing(root, limit=80):
    """v2 harness: show the repo layout so the model does not guess paths."""
    try:
        out = subprocess.run(["git", "ls-files"], cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20).stdout.split()
    except Exception:
        return ""
    if not out:
        return ""
    shown = out[:limit]
    more = f"\n... and {len(out) - limit} more files" if len(out) > limit else ""
    return "\n\nRepository files (paths are relative to the repo root):\n" + "\n".join(shown) + more


def _preload(session, cap=24000):
    """v4 harness (inferred from Aider): put source + test files and the first
    failing test output in the prompt so the model starts editing, not exploring."""
    try:
        files = subprocess.run(["git", "ls-files"], cwd=session.root, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=20).stdout.split()
    except Exception:
        return ""
    srcs = [f for f in files if f.endswith(".py")]
    srcs.sort(key=lambda f: (Path(f).name.startswith("test_") or "/tests/" in f"/{f}", f))
    parts, used = [], 0
    for f in srcs:
        try:
            text = (session.root / f).read_text(encoding="utf-8")
        except Exception:
            continue
        if used + len(text) > cap:
            continue
        used += len(text)
        numbered = "\n".join(f"{i + 1}\t{line}" for i, line in enumerate(text.splitlines()))
        parts.append(f"=== {f} ===\n{numbered}")
    out = ("\n\nFull contents of the repository's Python files (already read for you; "
           "do not re-read them):\n" + "\n\n".join(parts))
    try:
        first = session.run_tests()
        session.green = False
        out += "\n\nInitial test run (before any edit):\n" + first
    except Exception:
        pass
    return out


def _preload_v5(session, cap=14000, window=45):
    """v5: budgeted preload. Run tests first, rank files by relevance to the failure
    (traceback paths); small files whole, big ones as windows around referenced lines."""
    import re
    try:
        first = session.run_tests()
        session.green = False
    except Exception:
        first = ""
    try:
        files = subprocess.run(["git", "ls-files"], cwd=session.root, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=20).stdout.split()
    except Exception:
        return ""
    files = [f for f in files if f.endswith(".py")]
    hits = {}
    for m in re.finditer(r"([\w./\\-]+\.py):(\d+)", first):
        name = m.group(1).replace("\\", "/")
        for f in files:
            if f == name or name.endswith("/" + f) or f.endswith("/" + name):
                hits.setdefault(f, []).append(int(m.group(2)))

    def rank(f):
        t = Path(f).name.startswith("test_") or "/tests/" in f"/{f}"
        return (0 if f in hits and not t else 1 if f in hits else 2, t, f)

    parts, used = [], 0
    for f in sorted(files, key=rank):
        try:
            lines = (session.root / f).read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        keep, note = range(len(lines)), ""
        if sum(len(x) + 6 for x in lines) > cap // 3:
            if f not in hits:
                continue
            keep = sorted({i for n in hits[f] for i in range(max(0, n - window), min(len(lines), n + window))})
            note = " (excerpt around failure lines; use read_file for more)"
        body = "\n".join(f"{i + 1}\t{lines[i]}" for i in keep)
        if used + len(body) > cap:
            continue
        used += len(body)
        parts.append(f"=== {f}{note} ===\n{body}")
    return ("\n\nRelevant repository files (already read; do not re-read them):\n" + "\n\n".join(parts)
            + "\n\nInitial test run (before any edit):\n" + first[-3000:])


def _sys_pad():
    """E60: optional fixed system-prompt padding (owner configuration, PS_SYS_PAD=path) to occupy context."""
    path = os.environ.get("PS_SYS_PAD")
    return "\n\n" + Path(path).read_text(encoding="utf-8") if path else ""


def _compact(messages, budget, prompt):
    """v5: past 60% of the context budget, stub old bulky tool outputs."""
    stubbed = False
    if prompt < 0.6 * budget:
        return stubbed
    for m in messages[2:-6]:
        if m.get("role") == "tool" and len(m["content"]) > 500 and not m["content"].startswith("[elided"):
            m["content"] = "[elided older tool output to save context]"
            stubbed = True
    return stubbed


def _forget_read_repeats(calls):
    """After old output is stubbed, a re-read is needed, not a loop: drop repeat counts for read-only calls."""
    for key in [k for k in calls if isinstance(k, tuple) and k[0] in READ_ONLY]:
        del calls[key]


def _ctx_call(ctx, call, turn):
    name = call["function"]["name"]
    try:
        values = json.loads(call["function"]["arguments"] or "{}")
        fields = CTX_FIELDS[name]
        if not isinstance(values, dict) or values.keys() - fields.keys():
            raise ValueError("Expected an object with only declared arguments.")
        for key, kind in fields.items():
            if type(values.get(key)) is not (int if kind == "integer" else str):
                raise ValueError(f"{key} must be {kind}.")
    except ValueError as exc:  # includes JSONDecodeError
        return f"ERROR: {exc}"
    return ctx.call(name, values, turn)


def run_loop(session, client, task, turns, budget, log, result, runtime=None):
    if turns <= 0:
        return "blocked", "max_turns", "No model turns remain for editing."
    if getattr(session, "editor", "native") == "aider":
        from .aider_backend import run
        return run(session, client, task, budget, log, result, runtime)
    harness = os.environ.get("PS_HARNESS")
    if session.editable is not None:
        names = sorted(p.relative_to(session.root).as_posix() for p in session.editable)
        task += "\nOnly edit these files: " + json.dumps(names) + ". Do not write reproduction scripts."
    if harness in ("v2", "v3", "v4", "v5", "v6"):
        task += _file_listing(session.root)
    if harness == "v4" and not getattr(session, "_gate_resume", None):
        task += _preload(session) + "\n\nMake the fix with edit_file, then call run_tests."
    if harness in ("v5", "v6") and not getattr(session, "_gate_resume", None):
        task += _preload_v5(session) + "\n\nMake the fix with edit_file, then call run_tests."
    ctx_mode = os.environ.get("PS_CTX_MODE", "harness")  # E59: harness (v5 elision) | model | none
    if ctx_mode not in ("harness", "model", "none"):
        raise ValueError("PS_CTX_MODE must be harness, model or none.")
    if ctx_mode == "model" and harness != "v5":
        raise ValueError("PS_CTX_MODE=model is only supported with PS_HARNESS=v5.")
    messages = [
        {"role": "system", "content": BRIEF.read_text(encoding="utf-8") + (CTX_BRIEF if ctx_mode == "model" else "") + _sys_pad()},
        {"role": "user", "content": task},
    ]
    ctx = ContextManager(messages) if ctx_mode == "model" else None
    resumed = getattr(session, "_gate_resume", None)
    if resumed:
        messages, calls, adjustment, ctx = resumed
        messages.append({"role": "user", "content": session._gate_feedback})
    else:
        calls, adjustment = Counter(), 0
    session._gate_resume = None
    idle = 0
    green_turn = None
    emit(log, {"event": "start", "model": client.model, "endpoint": client.url,
               "max_turns": turns, "context_budget": budget, "harness": harness or "base",
               "initial_context_est": estimate([messages])})  # E76: preload size
    tools, cap, restricted = (TOOL_SCHEMAS + CTX_SCHEMAS if ctx else TOOL_SCHEMAS), int(os.environ.get("PS_COMPLETION_CAP", "2048")), False  # Inkling pilot deviation: always-on reasoning needs a larger cap
    if harness == "v6":
        cap = V6_COMPLETION_CAP
    offset = result["turns"] if resumed else 0
    for turn in range(offset + 1, offset + turns + 1):
        if cancelled():
            return "blocked", "cancelled", "Cancelled before the next model call."
        if runtime:
            client.request_timeout = runtime.remaining()
            session.router_runtime = runtime
        if harness == "v6":
            if calls[READS] >= V6_READ_LIMIT:
                tools = EDIT_ONLY_SCHEMAS
                if not restricted:
                    restricted = True
                    messages.append({"role": "user", "content": (
                        f"{calls[READS]} read-only calls in a row without an edit. Read-only tools are disabled "
                        "until you edit a file or run the tests. Last test output:\n"
                        + getattr(session, "last_test", "(tests have not been run)")[:800]
                        + "\nEdit the implementation file to fix the failing check, or call finish with status blocked.")})
            else:
                tools, restricted = TOOL_SCHEMAS, False
        prompt = estimate([messages, tools])
        if harness in ("v5", "v6") and ctx_mode == "harness":
            if _compact(messages, budget, prompt):
                _forget_read_repeats(calls)
                emit(log, {"event": "compact", "turn": turn, "prompt_before": prompt})  # E76: count compaction events
            prompt = estimate([messages, tools])
        live = os.environ.get("PS_BUDGET_MODE", "context") != "cumulative"  # default: budget caps live context; "cumulative" caps total spend
        remaining = budget - (0 if live else result["tokens_est"]) - prompt - adjustment
        if remaining <= 0:
            if session.green:
                return "done", "auto_finish", "Tests passed after the final edit."
            return "blocked", "context_budget", "The next request would exceed the context budget."
        result["turns"] += 1
        session.turn = turn
        emit(log, {"event": "turn", "turn": turn, "context_est": prompt + adjustment})
        message, usage = client.complete(messages, tools, min(cap, remaining))
        if runtime:
            runtime.remaining()
        observed = usage_count(usage, "prompt_tokens")
        if observed:
            adjustment = max(adjustment, observed - prompt)
        completion = usage_count(usage, "completion_tokens") or estimate(message)
        used = (observed or prompt + adjustment) + completion
        result["tokens_est"] += used
        emit(log, message)
        if not live and result["tokens_est"] > budget:
            return "blocked", "context_budget", "The model response exhausted the context budget."
        if os.environ.get("PS_VERIFICATION_GATE") == "1":
            session._gate_resume = (messages, calls, adjustment, ctx)
        messages.append(message)
        tool_calls = message.get("tool_calls", [])
        idle = 0 if tool_calls else idle + 1
        group = [message]
        for call_index, call in enumerate(tool_calls):
            if cancelled():
                return "blocked", "cancelled", "Cancelled before the next tool call."
            if runtime:
                runtime.remaining()
            name = call["function"]["name"]
            if ctx and name in CTX_FIELDS:
                output, repeated = _ctx_call(ctx, call, turn), False
                emit(log, {"event": "ctx", "tool": name, "turn": turn, "result": output[:200], **ctx.stats})
            else:
                output, repeated = dispatch(session, call, calls)
            if runtime:
                runtime.remaining()
                if call["function"]["name"] == "run_tests":
                    runtime.test_result(output)
            reply = {"role": "tool", "tool_call_id": call["id"], "content": clip(output)}
            if ctx:
                reply["content"] = f"[turn {turn}] " + reply["content"]
            emit(log, reply)
            messages.append(reply)
            group.append(reply)
            if session.finished:
                # Complete the protocol group without executing tools after finish.
                for pending in tool_calls[call_index + 1:]:
                    skipped = {"role": "tool", "tool_call_id": pending["id"],
                               "content": "Not executed: completion was already requested."}
                    messages.append(skipped)
                    group.append(skipped)
                    emit(log, skipped)
                if ctx:
                    ctx.record(turn, group)
                status, note = session.finished
                return status, "model_blocked" if status == "blocked" else None, note
            if repeated:
                if session.green:
                    return "done", "auto_finish", "Tests passed after the final edit."
                return "blocked", "loop_detected", "The model repeated the same tool call three times."
        if ctx and tool_calls:
            ctx.record(turn, group)
            group[-1]["content"] += "\n" + ctx.status(estimate([messages, tools]) + adjustment, budget)
        if session.green:
            if green_turn is None:
                green_turn = turn
            if turn > green_turn or turn == offset + turns:
                return "done", "auto_finish", "Tests passed after the final edit."
        else:
            green_turn = None
        if idle >= 3:
            return "blocked", "no_tool_calls", "The model stopped calling tools."
        if not tool_calls:
            messages.append({"role": "user", "content": "Use a tool or call finish."})
    return "blocked", "max_turns", f"Reached the limit of {turns} model turns."


def configured(args, key, env, default):
    return args[key] if key in args else os.environ.get(env, default)


def positive(value, name, ceiling=None):
    if type(value) is not int and (not isinstance(value, str) or not value.isascii() or not value.isdecimal()):
        raise ValueError(f"{name} must be a positive integer.")
    number = int(value)
    if number < 1 or (ceiling is not None and number > ceiling):
        raise ValueError(f"{name} must be in the supported range (1–{ceiling or 'unbounded'}).")
    return number


def handback(history):
    last = history[-1]
    reason = last.get("reason")
    advice = {
        "max_turns": "Split the task into a smaller change and name the target file.",
        "context_budget": "Split the task and provide a focused failing test and file hint.",
        "tests_failed": "Inspect the failing test output and name the implementation file to fix.",
        "model_blocked": "Clarify the acceptance requirement and name the target file; keep tests read-only.",
        "unverified": "Read the note for the check that refused. Fix the setup if no model call was made; otherwise revise the brief.",
        "test_files_modified": "Provide a failing test and request changes only to implementation files.",
    }.get(reason, "Inspect the failure, provide a focused failing test, and name the target file.")
    return {"what_was_tried": clip("; ".join(
                f"Attempt {r['attempt']} with {r['model']}: {r['status']} ({r.get('reason') or 'finished'}), "
                f"{r['turns']} turns; files: {', '.join(r['files_touched']) or '(none)'}" for r in history), 2000),
            "last_failure": clip((last.get("test_output") if last.get("test_output", "").startswith(("exit ", "Test command"))
                                  and not last["test_output"].startswith("exit 0") else None)
                                 or (f"Stopped: {last['status']} ({reason})." if reason == "model_blocked"
                                     else last["note"]), 2000),
            "files_touched": sorted({name for r in history for name in r["files_touched"]}),
            "suggested_next": advice}


def _gate_state(session):
    from .tools import capture
    snapshot = {}
    for name in session.walk_files():
        state = capture(session.root / name)
        if state is None:
            raise RuntimeError("File disappeared during verification.")
        data = os.fsencode(state.data) if isinstance(state.data, str) else state.data
        snapshot[name] = (state.mode, hashlib.sha256(data).digest())
    return snapshot


class CaseRejected(ValueError):
    """A generated case response that is well-formed transport but invalid data."""


CASE_ATTEMPT_LIMIT = 3
CASE_CONTRACT_LIMIT = 8000
CASE_PROMPT = (
    "Write one regression example for the fixed runner contract below. Return only a JSON object "
    "{\"input\": string, \"expected\": string}; each string at most 4096 characters. "
    "\"input\" is the literal data the runner receives on stdin: an example value, never source code, "
    "tests, commands, file names or targets. \"expected\" is the exact output the fixed program must "
    "write for that input under the contract. Choose an input on which the current, unfixed program "
    "is wrong because of the reported issue, so its output differs from \"expected\". "
    "Do not rely on behavior the contract does not state.\nRunner contract: ")


def _case_attempts():
    raw = os.environ.get("PS_CASE_ATTEMPTS", "1").strip() or "1"
    if raw not in {str(n) for n in range(1, CASE_ATTEMPT_LIMIT + 1)}:
        raise ValueError(f"PS_CASE_ATTEMPTS must be an integer from 1 to {CASE_ATTEMPT_LIMIT}.")
    return int(raw)


def _validate_case(content):
    if not isinstance(content, str) or len(content) > 16000:
        raise CaseRejected("Return a JSON object only, without tool calls.")
    try:
        case = json.loads(content)
    except ValueError:
        raise CaseRejected("The response was not a single JSON object.") from None
    if (type(case) is not dict or set(case) != {"input", "expected"}
            or any(type(v) is not str for v in case.values())):
        raise CaseRejected("Return exactly the string fields input and expected.")
    if any(len(v) > 4096 for v in case.values()):
        raise CaseRejected("Each string must be at most 4096 characters.")
    if any(0xD800 <= ord(c) <= 0xDFFF for v in case.values() for c in v):
        raise CaseRejected("Strings must be valid Unicode text without unpaired surrogates.")
    return json.dumps(case, ensure_ascii=True)


def profile_issue(profile):
    """The profile's reproducer applies only when neither task-level variable exists, even as an empty value."""
    if os.environ.get("PS_VERIFICATION_GATE") != "1":
        return None
    if "PS_ISSUE_REPRODUCER" in os.environ or "PS_CASE_RUNNER" in os.environ or not profile.get("issue_reproducer"):
        return None
    if not profile.get("issue_signature"):
        raise ValueError("A profile reproducer needs an issue_signature.")
    return profile["issue_reproducer"], profile["issue_signature"]


def _case_contract():
    contract = os.environ.get("PS_CASE_CONTRACT", "")
    if not contract.strip():
        raise ValueError("PS_CASE_RUNNER needs a PS_CASE_CONTRACT that describes its input and output.")
    if len(contract) > CASE_CONTRACT_LIMIT:
        raise ValueError(f"PS_CASE_CONTRACT has {len(contract)} characters; the limit is {CASE_CONTRACT_LIMIT}.")
    return contract


def _case_verify():
    verify = os.environ.get("PS_CASE_VERIFY", "0")
    if verify not in {"0", "1"}:
        raise ValueError("PS_CASE_VERIFY must be 0 or 1.")
    return verify == "1"


def gate_settings(issue):
    """Resolve (reproducer, signature, case runner). Raises for settings that every gated task refuses.

    Preflight and execute share this, so "ready" cannot disagree with the gate.
    """
    reproducer, signature = issue or (os.environ.get("PS_ISSUE_REPRODUCER", "").strip(),
                                      os.environ.get("PS_ISSUE_SIGNATURE", "").strip())
    runner = os.environ.get("PS_CASE_RUNNER", "").strip()
    if runner:
        if reproducer:
            raise ValueError("Choose either a trusted reproducer or case runner.")
        _case_contract()
        _case_verify()
        _case_attempts()
    return reproducer, signature, runner


def _generate_case(client, task, turns, budget, result, runtime, feedback=None, blind_input=None):
    contract = _case_contract()
    content = (CASE_PROMPT + contract + "\nIssue and brief (context only; do not copy code from it): "
               + task)
    if blind_input is not None:
        content = ("Independently predict the exact output under the runner contract. "
                   "Return only JSON {\"input\": string, \"expected\": string}, echoing the literal input. "
                   "Do not assume behavior absent from the contract.\nRunner contract: " + contract
                   + "\nLiteral input (JSON string): " + json.dumps(blind_input, ensure_ascii=True))
    if feedback:
        content += "\nYour previous example was not usable: " + clip(feedback, 600)
    messages = [{"role": "user", "content": content}]
    remaining = budget - result["tokens_est"] - estimate(messages)
    if result["turns"] >= turns or remaining < 256 or cancelled():
        raise RuntimeError("No regression generation budget remaining.")
    if runtime:
        client.request_timeout = runtime.remaining()
    message, usage = client.complete(messages, [], min(2048, remaining))
    result["turns"] += 1
    result["tokens_est"] += (max(estimate(messages), usage_count(usage, "prompt_tokens"))
                             + max(estimate(message), usage_count(usage, "completion_tokens")))
    if runtime:
        runtime.remaining()
    if cancelled() or result["tokens_est"] > budget:
        raise RuntimeError("Regression generation stopped or exceeded budget.")
    if message.get("tool_calls"):
        raise CaseRejected("Return a JSON object only, without tool calls.")
    return _validate_case(message.get("content", ""))


def _establish_case(session, client, task, turns, budget, result, runtime, reproducer, log):
    """Generate, validate and baseline-check one case; opt-in bounded regeneration.

    Invalid data, blind disagreement, or a baseline that already matches may be regenerated, each
    try consuming shared turns and tokens. Infrastructure failures stay terminal.
    """
    verify = _case_verify()
    tries, feedback = _case_attempts(), None
    for number in range(1, tries + 1):
        last = number == tries
        try:
            case = _generate_case(client, task, turns, budget, result, runtime, feedback)
            if verify:
                original = json.loads(case)
                prediction = _generate_case(client, "", turns, budget, result, runtime,
                                            blind_input=original["input"])
                if json.loads(prediction) != original:
                    raise CaseRejected("Independent prediction disagreed; choose a new example.")
                emit(log, {"event": "case_verified", "try": number})
        except CaseRejected as exc:
            if last:
                raise ValueError("Invalid regression case: " + str(exc)) from None
            feedback = str(exc)
            emit(log, {"event": "case_regeneration", "try": number, "reason": "invalid_case",
                       "feedback": feedback})
            continue
        baseline, _ = _gate_check(session, reproducer, runtime, case)
        if baseline == 1:
            return case
        if last:
            raise ValueError("Generated case did not reproduce a baseline mismatch.")
        feedback = ("The current, unfixed program already writes the expected output for that input, "
                    "so it does not reproduce the issue. Choose a different input it handles incorrectly.")
        emit(log, {"event": "case_regeneration", "try": number, "reason": "baseline_green",
                   "feedback": feedback})
    raise AssertionError("unreachable")


def _gate_check(session, command, runtime, case=None):
    if cancelled():
        raise RuntimeError("Verification cancelled.")
    if runtime:
        runtime.remaining()
    state = _gate_state(session)
    probe = Session(session.root, command)
    probe.router_runtime = runtime
    if case is not None:
        probe.verification_input = json.loads(case)["input"].encode("utf-8")
    output = probe.run_tests()
    if case is not None:
        if probe.test_exit_code != 0 or probe.test_timed_out:
            raise RuntimeError("Regression runner infrastructure failed: " + output)
        expected = json.loads(case)["expected"]
        if probe.verification_output_size > 4096:
            raise RuntimeError("Regression runner output exceeds limit.")
        try:
            actual = probe.verification_output.decode("utf-8", "strict")
        except UnicodeDecodeError:
            raise RuntimeError("Regression runner output is not valid UTF-8.") from None
        return_code = int(actual != expected)
        output = "Assertion mismatch" if return_code else "Assertion passed"
    if runtime:
        runtime.remaining()
    if cancelled():
        raise RuntimeError("Verification cancelled.")
    if state != _gate_state(session):
        raise RuntimeError("Files changed during verification.")
    if probe.test_timed_out or probe.test_exit_code not in (0, 1):
        raise RuntimeError("Verification infrastructure failed: " + output)
    return (return_code if case is not None else probe.test_exit_code), output


def _missing_checks(session, reproducer):
    missing = [name for name, value in (("tests (PS_TEST_COMMAND)", session.argv),
                                        ("an issue check (PS_ISSUE_REPRODUCER)", reproducer)) if not value]
    return "Verification is not configured. Missing: " + " and ".join(missing) + "."


def _failed_checks(issue_exit, tests_exit, case):
    """Name each result for the host. Never quotes the owner's check or its output."""
    issue = "generated regression case" if case is not None else "issue check (PS_ISSUE_REPRODUCER)"
    return "; ".join([
        f"The {issue} " + ("passed" if issue_exit == 0 else "still fails after the patch"),
        "the configured tests (PS_TEST_COMMAND) " + ("passed" if tests_exit == 0 else f"failed (exit {tests_exit})"),
    ]) + ". Both must pass."


def _issue_check(session, reproducer, signature, runtime):
    """Establish the defect before spending a model turn. Returns (exit code, refusal note or None)."""
    if not session.argv or not reproducer:
        return None, _missing_checks(session, reproducer)
    code, output = _gate_check(session, reproducer, runtime)
    if code != 1:
        return code, "Issue reproducer did not fail on baseline: it passed (exit 0) on the unpatched code."
    if signature and signature not in output:
        return code, "Issue reproducer failed on baseline without the expected signature."
    return code, None


def execute(session, client, task, turns, budget, keep, log_dir=None, attempts=1, fallback=None, runtime=None,
            issue=None):
    in_place = log_dir is None
    log_dir = log_dir or session.root / TRANSCRIPTS
    if linked(log_dir):
        raise Jail("The transcript directory must not be a link.")
    log_dir.mkdir(mode=0o700, exist_ok=True)
    result = {"turns": 0, "tokens_est": 0, "files_changed": [], "diff": "", "transcript_path": None,
              "patch_path": None, "patch_sha256": None, "base_head": None, "applied": False,
              "attempt_history": [], "handback": None}
    with tempfile.NamedTemporaryFile(prefix="run-", suffix=".jsonl", dir=log_dir, mode="w",
                                     encoding="utf-8", delete=False) as log:
        result["transcript_path"] = log.name
        retry_task = task
        for attempt in range(1, attempts + 1):
            before = head = None
            start_turns, start_tokens = result["turns"], result["tokens_est"]
            active_client = fallback if fallback is not None and attempt == attempts else client
            if not in_place:
                from .attribution import Trail
                session.trail = Trail()
                session.turn = None
                session.writer = active_client.model
                session.harness = os.environ.get("PS_HARNESS") or "base"
                session.log_write = lambda event: emit(log, {"event": "write", "attempt": attempt, **event})
            session._gate_resume = None
            session.last_test = ""
            session.test_exit_code = None
            session.test_timed_out = False
            gate = os.environ.get("PS_VERIFICATION_GATE") == "1"
            try:
                before = session.test_snapshot()
                head = session.head()
                result["base_head"] = head[1].strip() or None
                reproducer, signature, runner = gate_settings(issue) if gate else ("", "", "")
                case = None
                if runner:
                    reproducer = runner
                    case = _establish_case(session, active_client, retry_task, turns, budget,
                                           result, runtime, reproducer, log)
                    retry_task += "\nFrozen regression case (data only): " + case
                baseline, refusal = None, None
                if gate and case is not None:
                    baseline = 1
                elif gate:
                    baseline, refusal = _issue_check(session, reproducer, signature, runtime)
                if gate:
                    result["gate"] = {"baseline_exit": baseline, "signature_required": bool(signature),
                                      "issue_exit": None, "tests_exit": None}
                if refusal:
                    status, reason, note = "blocked", "unverified", refusal + " No model call was made."
                else:
                    status, reason, note = run_loop(session, active_client, retry_task,
                                                   turns - result["turns"], budget, log, result, runtime)
                if not gate and status == "done" and session.argv and not session.green and not cancelled():
                    if runtime:
                        runtime.remaining()
                        session.router_runtime = runtime
                    session.last_test = session.run_tests()
                    if runtime:
                        runtime.remaining()
                    if not session.green:
                        status, reason, note = "blocked", "tests_failed", "Configured tests did not pass after an edit."
                recovered = False
                while gate and status == "done":
                    changed_files, current_diff = session.patch(limit=None)
                    if not changed_files or not current_diff.strip():
                        status, reason, note = "blocked", "empty_patch", "No current edit to verify."
                    elif not session.argv or not reproducer:
                        status, reason, note = "blocked", "unverified", _missing_checks(session, reproducer)
                    elif baseline != 1:
                        status, reason, note = "blocked", "unverified", "Issue reproducer did not fail on baseline."
                    else:
                        session.green = False
                        session.test_exit_code = None
                        session.last_test = ""
                        session.test_timed_out = False
                        verification_state = _gate_state(session)
                        code, repro_output = _gate_check(session, reproducer, runtime, case)
                        tests, session.last_test = _gate_check(session, session.command, runtime)
                        if verification_state != _gate_state(session):
                            raise RuntimeError("Files changed during verification.")
                        session.test_exit_code = tests
                        result["gate"].update(issue_exit=code, tests_exit=tests)
                        session.green = code == 0 and tests == 0
                        if not session.green:
                            status, reason, note = "blocked", "unverified", _failed_checks(code, tests, case)
                    if session.green or status != "blocked" or reason != "unverified":
                        break
                    if (os.environ.get("PS_VERIFICATION_RECOVERY") != "1"
                            or recovered or baseline != 1 or not session.argv or not reproducer
                            or not changed_files or not current_diff.strip()
                            or getattr(session, "editor", "native") != "native"
                            or result["turns"] >= turns
                            or (os.environ.get("PS_BUDGET_MODE") == "cumulative"
                                and result["tokens_est"] >= budget)
                            or cancelled()):
                        break
                    changed, failures = session.restore_tests(before)
                    if changed or failures:
                        status, reason, note = "blocked", "test_files_modified", "Tests changed before recovery."
                        break
                    if session.head() != head:
                        status, reason, note = "blocked", "git_state_changed", "HEAD or branch changed."
                        break
                    if runtime:
                        runtime.remaining()
                    recovered = True
                    feedback = "Completion verification failed. Correct the repair once, then finish.\n"
                    if code:
                        feedback += "Issue reproducer: " + clip(repro_output, 1200) + "\n"
                    if tests:
                        feedback += "Configured tests: " + clip(session.last_test, 1200)
                    session._gate_feedback = feedback
                    session.finished = None
                    session.green = False
                    emit(log, {"event": "verification_recovery", "feedback": feedback})
                    status, reason, note = run_loop(
                        session, active_client, retry_task + "\n" + feedback,
                        turns - result["turns"], budget, log, result, runtime)
            except Exception as exc:
                from .router import Escalate
                escalation = (str(exc) if isinstance(exc, Escalate) else runtime.error(exc)) if runtime else None
                if escalation:
                    result["escalation_reason"] = escalation
                status, reason, note = "error", "execution_error", str(exc)
            try:
                if status == "done" and session.editable is not None and not session.has_edit():
                    status, reason, note = "blocked", "no_target_change", "No net edit in an authorized file."
                if before is not None:
                    changed, failures = session.restore_tests(before)
                    if changed:
                        status, reason = "blocked", "test_files_modified"
                        note = "Test files changed during the run: " + ", ".join(changed)
                        if failures:
                            note += ". Restore failed for " + ", ".join(failures)
                if head is not None and session.head() != head:
                    status, reason, note = "blocked", "git_state_changed", "HEAD or branch changed."
            except Exception as exc:
                status, reason, note = "error", "verification_error", f"{note} Verification failed: {exc}"
            row = {"attempt": attempt, "model": active_client.model, "status": status, "reason": reason,
                   "note": clip(note), "turns": result["turns"] - start_turns,
                   "tokens_est": result["tokens_est"] - start_tokens,
                   "files_touched": sorted(session.written), "test_output": clip(session.last_test, 2000)}
            result["attempt_history"].append(row)
            emit(log, {"event": "attempt", **row})
            retry = (status == "blocked" and reason not in {"test_files_modified", "git_state_changed"}
                     and not gate
                     and attempt < attempts and result["turns"] < turns and result["tokens_est"] < budget)
            if cancelled(final=not retry):
                status, reason, note = "blocked", "cancelled", "Cancelled. No proposal saved."
                row.update(status=status, reason=reason, note=note)
                result.pop("escalation_reason", None)
                retry = False
            if runtime and status != "done" and reason != "cancelled":
                _, partial = session.patch(limit=None)
                if partial:
                    partial_path = log_dir / (Path(log.name).stem + ".partial.diff")
                    partial_path.write_text(partial, encoding="utf-8")
                    result["partial_diff_path"] = str(partial_path)
                    result["partial_diff"] = clip(partial)
            if status != "done" and (retry or not keep):
                failures = session.rollback()
                if failures:
                    status, reason = "error", "rollback_failed"
                    note += ". Rollback skipped: " + ", ".join(failures)
                    row.update(status=status, reason=reason, note=clip(note))
                    retry = False
            if not retry:
                break
            retry_task = task + "\n\nPrevious attempt facts (edits were rolled back):\n" + json.dumps(handback(result["attempt_history"]))
            # Keep the same object for proposal capture, but discard all attempt state.
            session.original.clear()
            session.written.clear()
            session.created_dirs.clear()
            session.finished = None
            session.green = False
        try:
            result["files_changed"], result["diff"] = session.patch()
        except (OSError, Jail) as exc:
            note += f". Could not read the final patch: {exc}"
        result.update(status=status, note=clip(note), applied=in_place and bool(result["files_changed"]))
        final_test = result["attempt_history"][-1]["test_output"] if result["attempt_history"] else ""
        exit_code = session.test_exit_code
        outcome = ("not_configured" if not session.argv else
                   "timed_out" if session.test_timed_out else
                   "passed" if exit_code == 0 and session.green and status == "done" else
                   "inconclusive" if exit_code == 0 else
                   "failed" if final_test else "not_run")
        result["verification"] = {"outcome": outcome, "configured": bool(session.argv),
                                  "command": session.command or None, "exit_code": exit_code,
                                  "test_output": final_test or None}
        if reason:
            result["reason"] = reason
        if status != "done":
            result["handback"] = handback(result["attempt_history"])
        emit(log, {"event": "result", **result})
    return result


def _implement(args, runtime=None):
    task, workdir = args.get("task"), args.get("workdir")
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be a nonempty string.")
    if not isinstance(workdir, str) or not workdir.strip() or not Path(workdir).is_dir():
        raise ValueError("workdir must be an existing directory.")
    root = Path(workdir).resolve(strict=True)
    check_workdir(root)
    profile = load_profile(root)
    mode = args.get("mode", DEFAULT_MODE)
    if mode not in {"apply", "propose"}:
        raise ValueError("mode must be apply or propose.")
    turns = positive(configured(args, "max_turns", "PS_MAX_TURNS", 25), "max_turns", 60)
    budget = positive(configured(args, "context_budget_tokens", "PS_CTX_BUDGET", 24000),
                      "context_budget_tokens")
    attempts = positive(args.get("attempts", 1), "attempts", 3)
    fallback_model = args.get("fallback_model")
    if fallback_model is not None and (not isinstance(fallback_model, str) or not fallback_model.strip()):
        raise ValueError("fallback_model must be a nonempty local model identifier.")
    keep = args.get("keep_partial", False)
    if type(keep) is not bool:
        raise ValueError("keep_partial must be a boolean.")
    if {"endpoint", "test_command"} & set(args):
        raise ValueError("endpoint and test_command are owner configuration (PS_ENDPOINT, PS_TEST_COMMAND).")
    endpoint = os.environ.get("PS_ENDPOINT") or "http://127.0.0.1:11434/v1"
    model = args.get("model", os.environ.get("PS_MODEL", profile.get("model", "qwen3.5:9b")))
    command = os.environ.get("PS_TEST_COMMAND", profile.get("test_command", ""))
    issue = profile_issue(profile)
    if not isinstance(endpoint, str) or not isinstance(model, str) or not model.strip():
        raise ValueError("endpoint and model must be nonempty strings.")
    if not isinstance(command, str):
        raise ValueError("test_command must be a string.")
    brief_model = args.get("brief_model")
    if brief_model is not None and (not isinstance(brief_model, str) or not brief_model.strip()):
        raise ValueError("brief_model must be a nonempty label.")
    editor = os.environ.get("PS_EDITOR", "native")
    if editor not in {"native", "aider"}:
        raise ValueError("PS_EDITOR must be native or aider.")
    if editor == "aider" and (mode != "propose" or runtime is not None):
        raise ValueError("Aider requires local proposal mode without experimental routing.")
    strict = os.environ.get("PS_STRICT_FILES", "0")
    if strict not in {"0", "1"}:
        raise ValueError("PS_STRICT_FILES must be 0 or 1.")
    if strict == "1" and (mode != "propose" or editor != "native"):
        raise ValueError("PS_STRICT_FILES requires native proposal mode.")
    client = LocalModel(endpoint, model)
    client.cancelled = cancelled
    fallback = LocalModel(endpoint, fallback_model) if fallback_model is not None else None
    if fallback is not None:
        fallback.cancelled = cancelled
    with ACTIVE_LOCK:
        if root in ACTIVE:
            raise ValueError("A task is already running in this directory.")
        ACTIVE.add(root)
    try:
        if mode == "propose":
            from .patches import propose
            return propose(root, client, task, turns, budget, command, keep, execute, editor=editor, files=args.get("files"),
                           brief_model=brief_model, parent=args.get("_parent"), attempts=attempts, fallback=fallback, runtime=runtime, issue=issue)
        return execute(Session(root, command), client, task, turns, budget, keep, attempts=attempts, fallback=fallback, runtime=runtime, issue=issue)
    finally:
        with ACTIVE_LOCK:
            ACTIVE.remove(root)


def implement_local(args, runtime=None):
    started = monotonic()
    result = _implement(args, runtime=runtime)
    from .ledger import record
    seconds = monotonic() - started
    result["seconds"] = seconds
    result["executor"] = "local"
    if result.get("attempt_history"):
        result["model"] = result["attempt_history"][-1]["model"]
    warning = record(result, seconds, args.get("mode", DEFAULT_MODE))
    if warning:
        result["ledger_warning"] = warning
    return result


def implement(args):
    from .router import implement as routed
    return routed(args, implement_local)
