"""Lineage for a reviewed patch. This is local metadata, not a signed attestation."""
from difflib import SequenceMatcher
import hashlib
import re


class Trail:
    def __init__(self):
        self.paths = {}
        self.writes = []

    def write(self, name, before, after, turn, model):
        old = before.data.decode().splitlines(True) if before else []
        new = after.data.decode().splitlines(True)
        origins, deleted = self.paths.setdefault(name, ([(i, None) for i in range(len(old))], {}))
        event = {"path": name, "turn": turn, "model": model,
                 "after_sha256": hashlib.sha256(after.data).hexdigest()}
        self.writes.append(event)
        updated = []
        for tag, a, b, c, d in SequenceMatcher(None, old, new).get_opcodes():
            if tag == "equal":
                updated.extend(origins[a:b])
            else:
                for index, _ in origins[a:b]:
                    if index is not None:
                        deleted[index] = turn
                updated.extend([(None, turn)] * (d - c))
        self.paths[name] = updated, deleted
        return event

    def hunks(self, session, names, task):
        from .tools import capture
        for name in names:
            state = capture(session.safe(name, write=True))
            if state != session.written[name]:
                raise ValueError("File changed outside the editor after verification: " + name)
            before = session.original[name]
            old = before.data.decode().splitlines(True) if before else []
            new = state.data.decode().splitlines(True)
            origins, deleted = self.paths[name]
            for number, group in enumerate(SequenceMatcher(None, old, new).get_grouped_opcodes(), 1):
                turns = set()
                for tag, a, b, c, d in group:
                    if tag == "equal":
                        continue
                    turns.update(t for _, t in origins[c:d] if t is not None)
                    turns.update(deleted[i] for i in range(a, b) if deleted.get(i) is not None)
                yield {"path": name, "hunk": number, "turns": sorted(turns), "model": session.writer,
                       "old": [group[0][1], group[-1][2]], "new": [group[0][3], group[-1][4]],
                       "brief_sections": references(task, name)}


def references(task, name):
    """Only link literal path mentions. A mention doesn't establish intent."""
    heading = None
    hits = []
    for number, line in enumerate(task.splitlines(), 1):
        if re.match(r"^#{1,6}\s", line):
            heading = line.lstrip("# ").strip()[:160]
        if re.search(r"(?<![\w./-])" + re.escape(name) + r"(?![\w/-]|\.\w)", line):
            hits.append({"line": number, "heading": heading})
    return hits


def describe(session, client, task, result, names, brief_model, parent):
    verification = result["verification"]
    return {"brief_sha256": hashlib.sha256(task.encode()).hexdigest(),
            "brief_model": brief_model, "implementer_model": result["attempt_history"][-1]["model"],
            "endpoint": client.url.removesuffix("/chat/completions"),
            "editor": session.editor, "executor": "local",
            "harness": "aider-whole" if session.editor == "aider" else session.harness,
            "turns": result["turns"], "attempt": len(result["attempt_history"]),
            "verification": {k: verification[k] for k in ("command", "outcome", "exit_code")},
            "parent": parent, "writes": session.trail.writes,
            "hunks": list(session.trail.hunks(session, names, task))}


def blame(path):
    from .patches import load_proposal
    patch, record, _ = load_proposal(path)
    return {"patch_sha256": record["sha256"], "attribution": record.get("attribution"),
            "application": "receipt_present" if patch.with_name("applied").exists() else "no_receipt"}
