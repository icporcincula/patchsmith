---
name: delegate
description: Delegate a bounded, test-verified coding change to the configured local Patchsmith model. Use for a focused fix or mechanical change with clear acceptance criteria.
---

# Delegate one coding change

Use implement_task for a focused implementation change with a known test command: a small bug fix, caller update, or function with a precise specification. Keep exploratory design, broad rewrites, unclear requirements, and changes requiring test edits with the main agent. Split a large task before delegating.

Identify the checkout, implementation file hints, failing test name, and observable acceptance condition. The user configures the test command for this checkout through `PS_TEST_COMMAND`. Tests are read-only to the local loop.

Check task_preflight for the editor. For Aider, pass files as an explicit list of existing implementation paths relative to the checkout. Include brief_model only when its identity is known. Use blame with the returned patch_path to inspect the model, turns, verification and revision parent.

Use the default proposal mode for review. Omit model and endpoint arguments so the plugin uses the configured PS_MODEL and PS_ENDPOINT; never guess an address or switch to a hosted provider. Existing defaults also supply turn and token budgets. Use attempts only when a fresh context may help; attempts share one total budget.

Example task: "Fix normalize_name in names.py. test_names.py::test_spaces currently fails. Collapse repeated spaces and trim the ends; preserve letter case. Acceptance: the configured test suite passes. Do not edit tests."

In Hermes, use background=true for a potentially slow run and poll task_status with the exact job_id in the same Hermes process. Keep Hermes open and wait for the completed result. Completed handles are retained for the last 50 jobs in that process. In Codex and Claude Code, pass the task, absolute workdir, and a measured category when known and wait for the synchronous result (Claude Code names the tools `mcp__plugin_patchsmith_patchsmith__implement_task` and so on).

Read status, diff, and handback in the result. For a successful proposal, show the actual diff and saved patch path. Obtain approval of the concrete diff before applying it. If the user asked for a proposal only, asked to leave the checkout unchanged or declined, report that nothing was applied and stop there. Do not apply it, offer to apply it or suggest applying it next. Approval is a message the user sends; a next message suggested by the host app is not approval. In Hermes, supply the original patch_path and patch_sha256 to apply_patch after reviewing the entire saved patch. In Codex and Claude Code (which have no apply tool), verify the saved patch hash, confirm the checkout still matches the proposed base when one is reported, and check the patch against the current checkout before applying. After application, run the authorized tests in the source checkout and report their result.

On blocked or error, use the factual handback to narrow the next task or continue in the main agent. Do not repeat an unchanged failed request indefinitely. A done result without a configured test command is unverified.

The user can run /patchsmith status to see the last five recorded runs and the estimated local token total. Counts include repeated prompt processing, not financial savings. If no ledger exists yet, status reports no recorded runs.


## E39 routing contract

The owner sets `PS_ROUTER_MODE`: `frontier-only` (default), `local`, `shadow`, or `route`. Local always proposes a patch without requiring a category.
Use category `bug1`, `multifile`, `javascript`, `feature`, `offbyone`, `bug2`, or
`refactor` only when it accurately describes the task. In route mode unknown tasks stay frontier.
`blocked` is reserved for explicit must-refuse evaluation tasks, never ordinary work.
On `status="frontier_required"`, continue the returned task in the subscription host
(Sonnet is the intended default). Do not send it back to implement_task: escalation
is one-way. Read the full `frontier.partial_diff_path` when present; it contains
unverified context, has no apply manifest, and must not be applied as a successful
proposal. Source files were restored. No frontier transport is started by this tool.
In shadow mode, after completing the host work, call `record_router_outcome` with
the returned routing task_id, actual test pass/fail, actual turns, and elapsed seconds.
Do not record a handoff itself as a passing outcome or estimate missing measurements.
