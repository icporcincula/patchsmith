"""E39 routing. Frontier execution belongs to the subscription host, never an API."""

from collections import Counter
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import socket
from threading import Lock
from time import monotonic, time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from uuid import uuid4

from .guards import check_workdir, data_root
from .llm import local_url
from .tools import linked

TABLE = json.loads(Path(__file__).with_name("router_categories.json").read_text())
MAX_PROMPT_TOKENS = 24000
# Provisional operational values, TO MEASURE in a second RAM-pressure soak.
HTTP400_WINDOW_MINUTES = 5
CLEAN_WINDOW_MINUTES = 2
RAM_FLOOR_BYTES = 2 * 1024**3
PROMOTION_BAR = 0.10  # Frozen before shadow data; strictly below this bar.
STRUGGLE_TURNS = 10  # Fixed report definition, not fitted to observed outcomes.
MODES = {"local", "frontier-only", "shadow", "route"}
MUST_REFUSE = {key for key, row in TABLE.items() if row.get("must_refuse")}
LOCK = Lock()
HEALTH = {}


def threshold(name, default):
    value = float(os.environ.get(name, default))
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and nonnegative.")
    return value


def decide(category, prompt_tokens, health):
    if type(prompt_tokens) is not int or prompt_tokens < 0:
        return "frontier", "prompt_size_unknown"
    if prompt_tokens > MAX_PROMPT_TOKENS:
        return "frontier", "prompt_too_large"
    if not health.get("server_up"):
        return "frontier", "server_down"
    age = health.get("http400_age_seconds")
    if (
        age is not None
        and age < threshold("PS_ROUTER_HTTP400_MINUTES", HTTP400_WINDOW_MINUTES) * 60
    ):
        return "frontier", "recent_http400"
    if (
        health.get("clean_seconds", 0)
        < threshold("PS_ROUTER_CLEAN_MINUTES", CLEAN_WINDOW_MINUTES) * 60
    ):
        return "frontier", "health_recovering"
    free = health.get("free_ram_bytes")
    if free is None or free < threshold("PS_ROUTER_RAM_FLOOR_BYTES", RAM_FLOOR_BYTES):
        return "frontier", "ram_unknown" if free is None else "low_ram"
    row = TABLE.get(category)
    return (
        (row["decision"], "category_table") if row else ("frontier", "unknown_category")
    )


def free_ram():
    if os.name == "nt":
        import ctypes

        class Memory(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong)
                for name in (
                    "total",
                    "available",
                    "page_total",
                    "page_available",
                    "virtual",
                    "virtual_available",
                    "extended",
                )
            ]

        state = Memory()
        state.length = ctypes.sizeof(state)
        return (
            state.available
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state))
            else None
        )
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def note_failure(endpoint, reason):
    with LOCK:
        state = HEALTH.setdefault(endpoint, {})
        state["clean_since"] = time()
        if reason == "http400":
            state["http400"] = time()


def probe(endpoint):
    """No generation or restart. Unknown history requires a fresh clean window."""
    parsed = urlsplit(local_url(endpoint))
    up = False
    try:
        with socket.create_connection(
            (parsed.hostname, parsed.port or 80), timeout=0.2
        ):
            up = True
    except OSError:
        pass
    now = time()
    with LOCK:
        state = HEALTH.setdefault(endpoint, {"clean_since": now, "http400": now})
        if not up:
            state["clean_since"] = now
        age = now - state["http400"] if "http400" in state else None
        clean = now - state.get("clean_since", now)
    return {
        "server_up": up,
        "free_ram_bytes": free_ram(),
        "http400_age_seconds": age,
        "clean_seconds": clean,
    }


def append_event(row):
    root = data_root() / "router"
    if any(linked(p) for p in [root, *root.parents]):
        raise ValueError("Router storage must not contain links.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / "shadow.jsonl"
    if linked(path):
        raise ValueError("Router log must not be a link.")
    with LOCK, path.open("a", encoding="utf-8") as stream:
        stream.write(
            json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), **row})
            + "\n"
        )


def record_outcome(task_id, passed, turns, seconds):
    if (
        not isinstance(task_id, str)
        or len(task_id) != 32
        or any(c not in "0123456789abcdef" for c in task_id)
        or type(passed) is not bool
        or type(turns) is not int
        or turns < 0
        or type(seconds) not in (float, int)
        or not 0 <= seconds < float("inf")
    ):
        raise ValueError(
            "Expected task_id, boolean passed, nonnegative turns and finite seconds."
        )
    append_event(
        {
            "event": "outcome",
            "task_id": task_id,
            "passed": passed,
            "turns": turns,
            "seconds": seconds,
        }
    )
    return {"status": "recorded", "task_id": task_id}


class Escalate(RuntimeError):
    pass


class Runtime:
    def __init__(self, category, endpoint):
        row = TABLE[category]
        cap = (
            max(60, 2 * row["median_seconds"])
            if row["decision"] == "local_with_cap"
            else None
        )
        self.deadline = monotonic() + cap if cap else None
        self.endpoint = endpoint
        self.failures = Counter()

    def remaining(self):
        if self.deadline is None:
            return None
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise Escalate("wall_clock_cap")
        return remaining

    def test_result(self, output):
        if output.startswith("exit ") and not output.startswith("exit 0\n"):
            import re

            # Separate unittest failures so another changing failure cannot hide
            # an identical test/error pair. Unknown runners use their full output.
            blocks = re.findall(
                r"(?ms)^(?:FAIL|ERROR): .*?(?=^={5,}|^-{5,}\nRan |\Z)", output
            )
            signatures = {
                re.sub(r"\b\d+(?:\.\d+)?s\b", "<duration>", block)
                for block in (blocks or [output])
            }
            for signature in signatures:
                self.failures[signature] += 1
                if self.failures[signature] >= 2:
                    raise Escalate("repeated_test_failure")

    def error(self, exc):
        while exc is not None:
            if isinstance(exc, HTTPError):
                return "http400" if exc.code == 400 else None
            if isinstance(exc, (URLError, ConnectionError, TimeoutError)):
                return "connection_error"
            exc = exc.__cause__
        return None


def frontier(args, routing, partial=None):
    result = dict(partial or {})
    result.setdefault("executor", "none")
    result.setdefault("verification", {"outcome": "not_run", "exit_code": None})
    result.update(
        status="frontier_required",
        applied=False,
        routing=routing,
        frontier={
            "target": "sonnet",
            "task": args["task"],
            "workdir": args["workdir"],
            "partial_diff": result.get("partial_diff", result.get("diff", "")),
            "partial_diff_path": result.get("partial_diff_path"),
            "instruction": "Continue in the subscription host. Do not call implement_task again for this task. Partial edits are unverified context, not an approved patch.",
        },
    )
    result.setdefault("turns", 0)
    result.setdefault("tokens_est", 0)
    result.setdefault("files_changed", [])
    result.setdefault("diff", "")
    return result


def execution_mode():
    mode = os.environ.get("PS_ROUTER_MODE") or "frontier-only"
    if mode not in MODES:
        raise ValueError("PS_ROUTER_MODE must be frontier-only, local, shadow or route.")
    return mode


def implement(args, local):
    from .loop import BRIEF, TOOL_SCHEMAS, estimate

    if not isinstance(args.get("task"), str) or not args["task"].strip():
        raise ValueError("task must be nonempty.")
    if not isinstance(args.get("workdir"), str) or not Path(args["workdir"]).is_dir():
        raise ValueError("workdir must be an existing directory.")
    check_workdir(Path(args["workdir"]).resolve())
    if {"endpoint", "test_command"} & args.keys():
        raise ValueError("endpoint and test_command are owner configuration.")
    mode = execution_mode()
    category = args.get("category", "unknown")
    if not isinstance(category, str):
        raise ValueError("category must be a string.")
    if mode == "local":
        result = local({**args, "mode": "propose", "keep_partial": False})
        result["routing"] = {"mode": mode, "decision": "local", "reason": "owner_selected"}
        return result
    prompt = estimate(
        [
            [
                {"role": "system", "content": BRIEF.read_text(encoding="utf-8")},
                {"role": "user", "content": args["task"]},
            ],
            TOOL_SCHEMAS,
        ]
    )
    routing = {
        "task_id": uuid4().hex,
        "mode": mode,
        "category": category,
        "prompt_tokens": prompt,
        "decision": "frontier",
        "reason": "frontier_only",
    }
    endpoint = os.environ.get("PS_ENDPOINT") or "http://127.0.0.1:11434/v1"
    if mode != "frontier-only":
        routing["decision"], routing["reason"] = decide(
            category, prompt, probe(endpoint)
        )
    if mode == "shadow":
        append_event({"event": "decision", **routing})
    if mode != "route" or routing["decision"] == "frontier":
        return frontier(args, routing)
    runtime = Runtime(category, endpoint)
    # Route uses isolation even when legacy callers request apply. A failed partial
    # diff must never remain in the source checkout during a frontier handoff.
    values = {**args, "mode": "propose", "attempts": 1, "keep_partial": False}
    values.pop("fallback_model", None)
    started = monotonic()
    result = local(values, runtime=runtime)
    # Opt-in stall signal (unset = off, default behaviour unchanged). Uncalibrated:
    # stage 2 observed no natural fault, so any threshold is the operator's choice.
    stall = os.environ.get("PS_ROUTER_STALL_SECONDS")
    if stall and monotonic() - started > threshold("PS_ROUTER_STALL_SECONDS", stall):
        note_failure(endpoint, "stall")
    if result.get("reason") in {
        "cancelled",
        "test_files_modified",
        "git_state_changed",
        "rollback_failed",
        "verification_error",
    }:
        result["routing"] = routing
        return result
    reason = result.get("escalation_reason")
    if (
        result["status"] == "blocked"
        and category not in MUST_REFUSE
        and result.get("reason")
        not in {"test_files_modified", "git_state_changed", "rollback_failed"}
    ):
        reason = reason or "blocked"
    if reason:
        routing["escalation_reason"] = reason
        routing["escalated"] = True
        if reason in {"http400", "connection_error"}:
            note_failure(endpoint, reason)
        return frontier(args, routing, result)
    result["routing"] = routing
    return result
