"""E59: model-driven context management, opt-in via PS_CTX_MODE=model (Patchsmith v5 only).

The model gets two extra tools plus a live usage line. It decides when and what to
compact. Collapsed turns are archived, not deleted, and can be fetched again.
Concept source: NVIDIA NOOA dev note 2026-11-23 (reimplemented, not imported).
"""

import json

from .tools import clip

NOTICE_PCT = 85
SUMMARY_LIMIT = 2000
RETRIEVE_LIMIT = 4000
CTX_TOOLS = (
    ("collapse_events",
     "Replace the tool-call turns start..end (inclusive; turn numbers appear as [turn N]) with your own "
     "summary to free context. Originals are archived; fetch one back with retrieve_event.",
     {"start": "integer", "end": "integer", "summary": "string"}),
    ("retrieve_event", "Fetch the archived original of a collapsed turn by its number.", {"turn": "integer"}),
)
CTX_FIELDS = {name: fields for name, _, fields in CTX_TOOLS}
CTX_SCHEMAS = [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object",
                       "properties": {key: {"type": kind.rstrip("?")} for key, kind in fields.items()},
                       "required": [key for key, kind in fields.items() if not kind.endswith("?")],
                       "additionalProperties": False},
    }}
    for name, description, fields in CTX_TOOLS
]
CTX_BRIEF = (
    "\n\nContext management: your context window is limited and its usage is shown after each tool result. "
    "You may call collapse_events(start, end, summary) to replace older turns with a short summary you write; "
    f"retrieve_event(turn) fetches an archived original. Consider compacting only once usage reaches {NOTICE_PCT}%; "
    "compacting early wastes effort, and if the window fills the task is lost."
)


class ContextManager:
    def __init__(self, messages):
        self.messages = messages
        self.turns = {}      # turn -> live message objects
        self.archive = {}    # turn -> original text
        self.collapsed = set()
        self.stats = {"collapses": 0, "retrievals": 0, "errors": 0}

    def record(self, turn, group):
        self.turns[turn] = list(group)

    def call(self, name, values, current_turn):
        try:
            if name == "collapse_events":
                return self._collapse(values, current_turn)
            return self._retrieve(values)
        except ValueError as exc:
            self.stats["errors"] += 1
            return f"ERROR: {exc}"

    def _collapse(self, values, current_turn):
        start, end, summary = values["start"], values["end"], values["summary"].strip()
        if not summary or len(summary) > SUMMARY_LIMIT:
            raise ValueError(f"summary must be 1-{SUMMARY_LIMIT} characters.")
        if not 1 <= start <= end < current_turn:
            raise ValueError(f"need 1 <= start <= end < {current_turn} (the current turn cannot be collapsed).")
        live = [t for t in range(start, end + 1) if t in self.turns and t not in self.collapsed]
        if not live:
            raise ValueError("no live turns in that range.")
        doomed = {id(m): t for t in live for m in self.turns[t]}
        first = next(i for i, m in enumerate(self.messages) if id(m) in doomed)
        for t in live:
            self.archive[t] = json.dumps(self.turns[t])
            self.collapsed.add(t)
        self.messages[:] = [m for m in self.messages if id(m) not in doomed]
        self.messages.insert(first, {"role": "user", "content": f"[summary of turns {live[0]}..{live[-1]}] {summary}"})
        self.stats["collapses"] += 1
        return f"Collapsed turns {live[0]}..{live[-1]} ({len(live)} live turns)."

    def _retrieve(self, values):
        turn = values["turn"]
        if turn not in self.archive:
            raise ValueError(f"no archived turn {turn}.")
        self.stats["retrievals"] += 1
        return clip(self.archive[turn], RETRIEVE_LIMIT)

    @staticmethod
    def status(prompt, budget):
        pct = round(100 * prompt / budget) if budget else 0
        line = f"[context {prompt}/{budget} tokens, {pct}%]"
        if pct >= NOTICE_PCT:
            line += " CONTEXT PRESSURE: the window is nearly full. Collapse finished turns or finish the task."
        return line
