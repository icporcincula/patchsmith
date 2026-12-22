"""Owner defaults for hosts that start without PS_* variables, such as a desktop app.

Read once at startup from settings.json in the private data directory. Process
environment always wins. Task-specific commands are refused here because a stale
global value would silently apply to every project; use a project profile instead.
"""
import json
from pathlib import Path

ALLOWED = {
    "PS_ROUTER_MODE", "PS_ENDPOINT", "PS_MODEL", "PS_HARNESS", "PS_EDITOR", "PS_MAX_TURNS",
    "PS_CTX_BUDGET", "PS_STRICT_FILES", "PS_VERIFICATION_GATE", "PS_VERIFICATION_RECOVERY",
}


def settings_path(environ):
    return Path(environ.get("PS_DATA_DIR") or Path.home() / ".patchsmith").expanduser() / "settings.json"


def apply(environ):
    """Fill unset names. A malformed file raises instead of falling back to other behavior."""
    path = settings_path(environ)
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_size > 65536:
        raise ValueError(f"Invalid Patchsmith settings file: {path}")
    values = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(values, dict) or any(not isinstance(v, str) or not v for v in values.values()):
        raise ValueError(f"Patchsmith settings must be nonempty strings: {path}")
    if unknown := sorted(values.keys() - ALLOWED):
        raise ValueError(f"Not allowed in {path}: {', '.join(unknown)}")
    for name, value in values.items():
        environ.setdefault(name, value)
    return path
