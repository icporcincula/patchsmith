# E39 implementer router

Implemented locally on `feature/e39-router`, based on `feature/claude-code-plugin`.
The evidence/spec is maintained in the parent research repository at
`docs/small-evals/e39-router-design.md`. This code does not establish new model
accuracy, timing, or quota results.

## Host contract

`PS_ROUTER_MODE` is owner configuration, not a tool argument:

| Mode | Behavior |
| --- | --- |
| `frontier-only` (default) | No local probe or generation; return `frontier_required`. |
| `local` | Always use an isolated local proposal. No category, benchmark gates or automatic escalation. |
| `shadow` | Probe local readiness, log a decision, return `frontier_required`. No local generation. |
| `route` | Apply the table and health/size gates, then either return a frontier handoff or run one isolated local attempt. |

There was no frontier executor in this plugin. The frontier path is an explicit
handoff to the calling subscription assistant, with Sonnet as the intended target;
it does **not** invoke a hosted API, start Claude CLI, or claim frontier completion.
The host must continue the task and must not re-delegate that task to implement_task.
Codex hosts need an appropriate subscription assistant for Sonnet execution; this
plugin cannot select the host's model. A live host round-trip remains unmeasured.

`category` is optional in implement_task and queue_task. Unknown/missing categories
route frontier. Do not infer categories by keywords or label harder fixtures as a
measured category without evidence. `router_categories.json` freezes bug1,
multifile, javascript as local; feature/offbyone as capped local (60/62 seconds);
bug2/refactor as frontier. `blocked` is the explicit must-refuse evaluation category.
The prompt estimate includes the actual task, system brief and tool schema using
the existing estimator. Over 24,000 estimated prompt tokens routes frontier.

The table is evidence for Edge0-120B-q3k, not an automatic endorsement of any other
configured model. Configure the intended local model/endpoint before route mode;
this implementation does not install, select, or restart a server. Local requests
use temperature 0 and thinking off. No local model was run during implementation.

## Health and runtime limits

The health probe uses a TCP connection (0.2-second timeout) and OS free-RAM data;
it cannot prove inference readiness or detect a restart that stays reachable.
Named, owner-configurable **provisional values, to measure**:

| Environment | Named default | Value |
| --- | --- | --- |
| `PS_ROUTER_HTTP400_MINUTES` | `HTTP400_WINDOW_MINUTES` (N) | 5 minutes |
| `PS_ROUTER_CLEAN_MINUTES` | `CLEAN_WINDOW_MINUTES` (M) | 2 minutes |
| `PS_ROUTER_RAM_FLOOR_BYTES` | `RAM_FLOOR_BYTES` | 2 GiB |

Unknown RAM fails closed. Health state is process-local and keyed by endpoint.
On a new process/endpoint the router conservatively starts a full HTTP-400 cooldown
as well as a clean window, because prior error history is unknown. Observed
connection failures reset the clean window; HTTP 400 resets both. Separate host
processes do not share live failure observations. Shadow probing adds a small
bounded readiness check; it adds no model generation.

Route mode forces proposal isolation, one attempt, no local fallback and rollback
of failed edits. Blocked tasks outside the must-refuse set, cap expiry, HTTP 400,
connection failures and repeated identical test errors return frontier_required.
Protected-test/Git-state/verification/rollback failures remain blocked or error;
they never trigger a frontier bypass. Unittest failure blocks are compared
individually; other test runners use their full failure output with elapsed times
normalized. Differing output can therefore miss a repeated underlying failure.

Caps use monotonic elapsed time, checks before/after model and tool calls, and
remaining-time limits on model requests and test subprocesses. Cleanup and other
filesystem/Git operations can add overhead beyond the cap; this is not hard
real-time cancellation. Local uncapped categories retain existing turn/token limits.

Before rollback, the full partial diff is saved alongside the transcript as
`*.partial.diff`; the handoff includes its path and a clipped inline preview.
It has no apply manifest and is **unverified context**, not a successful proposal.
Source checkout bytes remain unchanged. Completed local proposals retain existing
review/apply safeguards. The Python `implement_local` entry remains available for
the explicit direct-local benchmark and local-engine regression tests.

## Shadow outcomes and report

Private log: `<PS_DATA_DIR or ~/.patchsmith>/router/shadow.jsonl`.
One decision row per task records task_id, category, prompt tokens, decision,
reason and UTC timestamp; no task text or source diff is logged there.
After actual frontier work, the host calls `record_router_outcome(task_id, passed,
turns, seconds)` (MCP or Hermes). Outcomes are separate append-only rows joined by
task_id; handoffs themselves are never counted as outcomes.

Run `python -B eval/shadow_report.py PATH_TO_JSONL`. The fixed disagreement is
frontier failure **or more than 10 host turns**, among completed decisions in
`local` plus `local_with_cap`. The promotion bar is strictly **below 10%**, fixed
before collecting shadow outcomes. The reverse metric reports frontier decisions
whose frontier outcome was easy. Missing outcomes are reported and prevent a
below-bar verdict. Zero observations produce null rates; duplicates/malformed
records fail rather than silently biasing the result. This proxy cannot establish
local accuracy, and the report never changes modes automatically. No real shadow
outcomes have been collected.

## Harder fixtures and verification

Ten multi-file synthetic maintenance tasks live in `tests/fixtures/h01_*` through
`h10_*`, with task briefs and unchanged independent unittest contracts. They cover
cursor pagination, stock reservations, CSV import, access policy, retries, backup
retention, event replay, layered configuration, search and interval union.
They are broader contract checks than the original tiny fixtures, not real-repo
tasks or validated difficulty/accuracy evidence.

`eval/harder_tasks.json` is the task manifest; all categories deliberately remain
unknown. `eval/harder_references.json` contains reference repairs outside the
fixture directories and must never be copied into a model's task checkout.
`python -B eval/validate_harder.py` checks each seed fails and its reference passes
with byte-identical tests. `eval/run_eval.py --harder` selects these fixtures in
the explicit direct-local harness; running it needs separate GPU availability.
No fixture was run against Claude or a local model for this change.

Offline checks: `python -B -m pytest tests -q --disable-plugin-autoload
-p no:cacheprovider --tb=short`, `python -m ruff check .`, and Python compileall.
The test suite uses temporary loopback fake servers and needs loopback access.
