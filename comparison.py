"""Sequential, proposal-only comparison of two local models."""

import json


def compare(args):
    if not isinstance(args, dict) or not {"task", "workdir", "models"} <= set(args) or set(args) - {"task", "workdir", "models", "files", "brief_model"}:
        raise ValueError("Provide task, workdir and two model names.")
    models = args["models"]
    if (not isinstance(models, list) or len(models) != 2
            or any(not isinstance(model, str) or not model.strip() for model in models)
            or models[0].strip() == models[1].strip()):
        raise ValueError("models must contain two distinct local model names.")
    from .loop import implement
    results = []
    for model in models:
        try:
            result = implement({"task": args["task"], "workdir": args["workdir"],
                                "model": model, "mode": "propose", "files": args.get("files"),
                                "brief_model": args.get("brief_model")})
        except Exception as exc:
            result = {"status": "error", "reason": "execution_error", "note": str(exc), "applied": False}
        results.append({"model": model, "result": result})
    arms = [item["result"] for item in results]
    count = sum(arm["status"] == "done" and bool(arm.get("patch_path")) for arm in arms)
    if count == 2:
        status, note = "done", "Review both saved diffs and their individual verification results."
    elif count:
        status, note = "partial", "Only one proposal was saved. A two-model comparison is unavailable."
    elif all(arm["status"] == "frontier_required" for arm in arms):
        status, note = "frontier_required", "No proposals. Continue once in the host without re-delegating."
    else:
        status, note = "error", "No proposals were saved. Inspect each model's result."
    return {"status": status, "comparisons": results, "proposal_count": count, "note": note}


def compare_tool(args, **kwargs):
    try:
        return json.dumps(compare(args))
    except Exception as exc:
        return json.dumps({"status": "error", "reason": "comparison_failed", "note": str(exc)})
