# Opt-in completion verification

Set `PS_VERIFICATION_GATE=1`, `PS_TEST_COMMAND`, and `PS_ISSUE_REPRODUCER` in trusted caller configuration. The model cannot supply the reproducer through finish arguments. Default v5 behavior is unchanged.

The issue command must exit 1 on the attempt baseline before model edits and exit 0 on the current nonempty patch. The configured test command must then exit 0. Explicit and automatic completion share this gate; cached green results do not satisfy it. An always-green reproducer, missing configuration, empty patch, timeout, command launch failure, or exit other than 0/1 cannot establish resolution. Callers must choose a regression assertion whose exit 1 specifically means the reported issue reproduced; exit codes alone cannot distinguish a misconfigured assertion from a defect.

Checks run inside the verification exception boundary, before test restoration and the HEAD/branch guard. File snapshots reject mutations during commands, and checks honor cancellation and the shared runtime. Test files are still restored and HEAD changes still block completion. Commands are trusted executable configuration and must be read-only; filesystem snapshots detect final differences, not transient writes restored before the command exits.

Offline coverage: explicit/automatic finishes, missing evidence, always-green baseline, genuine repair, stale green results, empty edits, and infrastructure exit failures. No model or GPU runs are required.

## Example for a Python project

Choose a focused regression test that already exists in the checkout and fails for the reported defect. Run both commands from the checkout root. For example, in PowerShell, replace the test selector with your own before starting Patchsmith.

```powershell
$env:PS_VERIFICATION_GATE = "1"
$env:PS_ISSUE_REPRODUCER = "python -B -m pytest -p no:cacheprovider tests/test_parser.py::test_empty_input"
$env:PS_TEST_COMMAND = "python -B -m pytest -p no:cacheprovider tests"
```

Unset `PS_VERIFICATION_GATE` to restore the default. A blocked gated attempt follows existing rollback policy but does not start another outer attempt. Use a clean environment with caches outside the checkout. Verification hashes visible files, so generated files can cause a refusal and large repositories add I/O cost. Hidden paths are outside this check. A green result only covers the chosen checks.

## Bounded correction (2026-12-18)

A native-editor completion with valid failing baseline evidence and exit-1 check failures gets one correction opportunity within the same attempt. Failed-check output is clipped to 1,200 characters per check. The conversation, repetition counters, token accounting and runtime are retained; only remaining turns are available. Both checks run again on the latest patch using the original baseline result. Exhaustion does not start another outer attempt. Missing evidence, infrastructure errors, test changes, HEAD changes and cancellation do not qualify. Aider does not support conversation continuation here and receives no correction opportunity.

The baseline is measured once, rather than replayed by temporarily undoing edits. This avoids extra workspace mutation; trusted commands and baseline specificity remain caller responsibilities. Test restoration and final HEAD checks still apply. Gate-disabled behavior is unchanged.

Explicit finish records its complete native tool group before recovery. Any additional calls in that response receive a skipped result and are not executed, preserving valid tool-call history on resume.
