"""Join append-only shadow decisions/outcomes; missing outcomes never count as passes."""

import argparse
import json
from pathlib import Path

PROMOTION_BAR = 0.10
STRUGGLE_TURNS = 10


def report(rows):
    decisions, outcomes = {}, {}
    for row in rows:
        key = row["task_id"]
        if row.get("event") == "decision" and row.get("mode") == "shadow":
            if key in decisions:
                raise ValueError(f"Duplicate decision: {key}")
            decisions[key] = row
        elif row.get("event") == "outcome":
            if key in outcomes:
                raise ValueError(f"Duplicate outcome: {key}")
            if (
                type(row.get("passed")) is not bool
                or type(row.get("turns")) is not int
                or row["turns"] < 0
            ):
                raise ValueError(f"Invalid outcome: {key}")
            outcomes[key] = row
    local = {
        k for k, v in decisions.items() if v["decision"] in {"local", "local_with_cap"}
    }
    completed = local & outcomes.keys()
    struggled = lambda row: not row["passed"] or row["turns"] > STRUGGLE_TURNS
    disagreements = sum(struggled(outcomes[k]) for k in completed)
    reverse = {
        k for k, v in decisions.items() if v["decision"] == "frontier"
    } & outcomes.keys()
    rate = disagreements / len(completed) if completed else None
    return {
        "local_completed": len(completed),
        "local_pending": len(local - outcomes.keys()),
        "local_disagreements": disagreements,
        "local_disagreement_rate": rate,
        "frontier_completed": len(reverse),
        "frontier_easy": sum(not struggled(outcomes[k]) for k in reverse),
        "frontier_easy_rate": sum(not struggled(outcomes[k]) for k in reverse)
        / len(reverse)
        if reverse
        else None,
        "orphan_outcomes": len(outcomes.keys() - decisions.keys()),
        "promotion_bar": PROMOTION_BAR,
        "struggle_turns": STRUGGLE_TURNS,
        "below_bar": rate is not None
        and rate < PROMOTION_BAR
        and not (local - outcomes.keys()),
        "note": "Descriptive proxy only: frontier success does not establish local correctness. No automatic promotion.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path)
    args = parser.parse_args()
    rows = [
        json.loads(line)
        for line in args.jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    print(json.dumps(report(rows), indent=2))
