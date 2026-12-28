# Changelog

## Current

2026-12-28 - Proposal-only guidance. In a local Codex Desktop run, the app predicted "Apply the revised patch" as the next message even though the prompts said to leave the checkout unchanged. That text comes from Desktop's **Show predictions** setting, not from Patchsmith, and nothing was applied. The MCP server instructions and the delegate skill now tell the host to stop after a proposal-only request or a decline. Applying a reviewed patch on request works as before. The [walkthrough](docs/CODEX-DEMO.md) covers folder trust, declining by message, predictions and Start menu launches. Not in the alpha.3 tag. The effect on predictions is untested, and an independent Desktop run is still needed.

2026-12-28 - The parser walkthrough now records `git status --short` and raw file hashes before the run and compares them after both proposals are declined. This accounts for files that were already there and catches line-ending changes that Git can hide. Documentation only; the alpha.3 tag is unchanged. An independent Codex Desktop run is still needed.

2026-12-28 - Prepared [v0.4.0-alpha.3](https://github.com/icporcincula/patchsmith/releases/tag/v0.4.0-alpha.3), an experimental prerelease containing the entries below dated after alpha.2 (18 December). The README install, upgrade and version checks now target it. Native editing and host handoff stay the defaults, and the verification gate stays opt-in. The Hermes catalog pin is unchanged.

2026-12-28 - Launch smoke-test fixes. The Claude Code install command is now `claude plugin marketplace add ./`; the version table explains what each tag shows. `task_preflight` uses the gate's own settings code, so it no longer reports `ready` for settings every task refuses. A gate refusal names the failed check. A whitespace-only `PS_CASE_CONTRACT` is now refused. The approval walkthrough test no longer rewrites the Git index it compares.

2026-12-27 - **Default change:** bounded recovery is now off when the verification gate is on. Set `PS_VERIFICATION_RECOVERY=1` to restore it. The gate itself is unchanged.

2026-12-27 - Merged the local verification work into `main`, plus two leftovers from the E39 router branch: compaction events in run logs and an opt-in, uncalibrated router stall signal (`PS_ROUTER_STALL_SECONDS`, off by default). The router branch's held-out tasks and reference answers remain unpublished. In a [50-case repeat](https://github.com/icporcincula/porsync-research/tree/33611bf/docs/small-evals/trusted-recovery-repeat-2026-12-27), recovery added no passing returns over the gate alone, so its default was changed separately above.

2026-12-22 - `regression_check.py` no longer lists the folders above the check file. A temporary folder deleted during that listing made valid checks fail collection.

2026-12-22 - The verification gate now checks the reproducer before any model turn and can require a failure signature. Added `regression_check.py`, per-project reproducers, startup `settings.json` defaults and forwarding for `PS_STRICT_FILES` and `PS_ISSUE_SIGNATURE`. Behavior with the gate off is unchanged.

2026-12-22 - A failed `edit_file` match now says whether an earlier edit already replaced the text and shows the current lines.

2026-12-22 - Added opt-in strict file scope for native proposals. Green tests alone cannot complete a strict proposal without an authorized edit.

2026-12-19 - The parser walkthrough now catches fixes that preserve zero but drop empty strings. The scripted review checks for a clean checkout and the original failing test before any approval.

2026-12-19 - Pinned the desktop walkthrough to [v0.4.0-alpha.2](https://github.com/icporcincula/patchsmith/releases/tag/v0.4.0-alpha.2) (`00e3f91`). Documented Codex reinstalls and cache checks. Reserved `0.4.0-alpha.3` for the next JSON plugin packages and added release checks. No change to the published tags or Hermes catalog.

2026-12-19 ? Claude defaults to the native editor. Claude and Codex forward both case controls. Editors stop when case generation or prediction uses the final turn.

Stage 1 adds opt-in blind expectation agreement via `PS_CASE_VERIFY=1`; v5 defaults remain unchanged.

Opt-in model-generated string regression cases use an owner-configured fixed runner before edits and during final verification.

The opt-in [verification gate](docs/verification-gate.md) supports one bounded native correction before final verification.

The source branch now supports [optional Aider editing and proposal attribution](docs/EDITORS.md). Native editing remains the local default.

[v0.4.0-alpha.1](https://github.com/icporcincula/patchsmith/releases/tag/v0.4.0-alpha.1) pins the experimental source at `e28bfd5`. Host handoff remains the default. See [the execution modes](docs/ROUTER.md).

## 2026-12-18 - Unreleased generated-case fixes from the pilot audit

The case prompt now asks for a literal stdin value and its exact output, not source code or tests. Unpaired surrogates are rejected before any runner call. Opt-in `PS_CASE_ATTEMPTS` (1 to 3, default 1, unchanged behavior) allows bounded regeneration of an invalid or already-green case. Each attempt uses shared turns and tokens. Runner infrastructure failures stay terminal. Case runs compare stdout only, and invalid UTF-8 output is reported as an infrastructure error. Offline tests cover each path.

## 2026-12-18 - Unreleased declarative regression cases

Generate one bounded input/expected-output case before editing; require baseline mismatch and exact final output plus the suite. Runner failures remain infrastructure errors. Shared budgets and correction reuse the frozen case.

## 2026-12-18 - Unreleased verification recovery

Retain the native conversation and shared budgets for one correction after actionable completion-check failures. Invalid evidence and safety or infrastructure failures stop without recovery. Offline scripted coverage includes both completion paths and budget exhaustion.

## 2026-12-15 - Unreleased proposal tools

Added the Aider whole-file adapter, editor preflight and a read-only `blame` view with brief identity, write turns, verification and revision lineage. Older proposals still load.

## 2026-12-15 - First experimental source release

- Forward PS_HARNESS through Codex and log it for each run. Host manifest versions remain independent.
- Added a [Codex replay](docs/CODEX-DEMO.md), [archived comparison instructions](docs/AIDER.md) and [tester invitation](https://github.com/icporcincula/patchsmith/issues/4) after the tag.

## 2026-12-14 - Local proposal workflow

- Forward the owner's `PS_DATA_DIR` through the Codex plugin so separate profiles can keep proposals and history apart.
- Set `PS_ROUTER_MODE=local` to run a task without a routing category. Preflight checks the server's model list.
- Comparisons count saved patches and preserve each outcome. Local results include the test command and exit code.
- Use `cancel_task` for background jobs. Running jobs stop at a checkpoint.
- Hermes callers must now pass the original `patch_sha256` with `patch_path`. Application consumes the proposal once.
- Reproduce the offline walkthrough with `python -B -m pytest tests/test_local_review.py -q`. The server responses are scripted. Desktop installation and real model performance remain unverified.

## 2026-11-14 — E39 router

- Fixed JSON categories, prompt-size and provisional health gates.
- Route-only escalation, isolated partial-diff handoffs and temperature 0.
- Shadow decision/outcome logging and report with frozen 10% bar.
- Ten multi-file fixtures, reference gate and direct-local harness selection.
- Code only; model measurements are in the public porsync-research evidence packages (E39, E44, E45, E58, E59).

## Prior current state


Pull requests to `main` are checked on Windows and Linux and merged manually by the maintainer. Coding tasks produce isolated proposals by default.

The Codex desktop beta exposes proposal generation, revision, comparison,
preflight, status, hardware inspection and a process-local task queue through
MCP. Owner-managed project profiles set per-checkout defaults. Coding results
report whether tests actually ran and passed.

## 2026-11-13

- Bumped the Codex plugin manifest to 0.2.0 for the new feature set.
- Added sequential, proposal-only comparison of two local models.
- Added a process-local task queue and Codex queue/poll tools.
- Added an explicit verification outcome and test output to coding results.
- Added proposal revision from a saved patch and reviewer feedback.
- Added a read-only task preflight for Hermes and Codex.
- Exposed recent-run summaries and hardware inspection through the Codex MCP server.
- Added owner-managed per-project test and model profiles in private plugin storage.
- Added the Codex plugin marketplace, a proposal-only MCP tool and a stdio regression test.
- Defaulted coding tasks to proposal mode and preserved explicit direct apply for benchmarks and callers that need it.
- Protected additional Python, Go, and JavaScript/TypeScript test files and conventional test directories.
- Added offline CI and pre-commit checks, documented publishing, and replaced the placeholder GitHub install command.

## 2026-12-18 - Native finish history repair

Record explicit-finish context groups and answer trailing tool calls as skipped before recovery. Added offline coverage for protocol completeness and prevention of edits after finish.

## 2026-12-19

- Added opt-in `PS_CASE_VERIFY=1` blind expectation agreement before generated
  cases may reach the runner, with bounded regeneration and shared budgets.
  Defaults remain unchanged; stage 1 has no benchmark, merge or release.

## 2026-12-20
- Add independent PS_VERIFICATION_RECOVERY control; preserve the existing default and bounded safety checks.

- 2026-12-20: Expand offline recovery regressions for unset/explicit enabled settings, invalid values and Codex manifest forwarding; document empty host environment normalization.
- Fix Claude plugin forwarding of PS_VERIFICATION_RECOVERY so explicit 0/1 reaches the MCP process.
