# Opt-in completion verification

Set `PS_VERIFICATION_GATE=1`, `PS_TEST_COMMAND`, and `PS_ISSUE_REPRODUCER` in trusted caller configuration. The model cannot supply the reproducer through finish arguments. Default v5 behavior is unchanged.

The issue command must exit 1 on the attempt baseline before model edits and exit 0 on the current nonempty patch. The configured test command must then exit 0. Explicit and automatic completion share this gate; cached green results do not satisfy it. An always-green reproducer, missing configuration, empty patch, timeout, command launch failure, or exit other than 0/1 cannot establish resolution. Callers must choose a regression assertion whose exit 1 specifically means the reported issue reproduced; exit codes alone cannot distinguish a misconfigured assertion from a defect.

Checks run inside the verification exception boundary, before test restoration and the HEAD/branch guard. File snapshots reject mutations during commands, and checks honor cancellation and the shared runtime. Test files are still restored and HEAD changes still block completion. Commands are trusted executable configuration and must be read-only; filesystem snapshots detect final differences, not transient writes restored before the command exits.

Offline coverage: explicit/automatic finishes, missing evidence, always-green baseline, genuine repair, stale green results, empty edits, and infrastructure exit failures. No model or GPU runs are required.

The baseline check runs before the first model request. A missing, already-green or erroring check stops the attempt with zero model turns. Set `PS_ISSUE_SIGNATURE` to text the baseline output must contain, so a failure for another reason does not count. Results include a `gate` object with the baseline, issue and test exit codes. A refusal note names which check failed. It never quotes the check or its output.

`task_preflight` resolves these settings with the same code as the gate. It reports `needs_setup` and the reason for a runner without a contract, a contract over 8,000 characters, a runner combined with a reproducer, an invalid `PS_CASE_VERIFY` or `PS_CASE_ATTEMPTS`, and a profile reproducer without a signature. An empty `PS_ISSUE_REPRODUCER` or `PS_CASE_RUNNER` in the environment still hides the project profile, so unset it instead. The Codex and Claude Code server drops empty values at startup.

`python -B regression_check.py /outside/the/checkout/test_issue.py` is a ready-made reproducer for pytest files. It exits 1 only when test bodies failed, 0 only when every test passed and 3 for collection errors, fixture errors, skips and empty files. It prints exception messages, never source, and refuses a file inside the checkout. Keep the file outside so the model cannot read or change it. With `PS_VERIFICATION_RECOVERY=1`, failed-check output is shown to the model once. Use `0` when the check must stay independent of the model.

A host started without `PS_*` variables, such as a desktop app, reads owner defaults from `settings.json` in the data directory (`~/.patchsmith` for Codex and Claude Code). The process environment wins. Commands are refused there. Set them per project from this folder, using the same data directory as the host:

```powershell
$env:PS_DATA_DIR = "$HOME\.patchsmith"
python -B profile_cli.py C:\path\project --test-command "python -B -m pytest -q" --issue-reproducer "python -B C:\patchsmith\regression_check.py C:\checks\test_issue.py" --issue-signature "AssertionError: zero was dropped"
```

A profile is read for each task, so no restart is needed. Rerun without the issue options to clear them. A reproducer left over from a fixed issue is already green and stops the next task.

## Example for a Python project

Choose a focused regression test that already exists in the checkout and fails for the reported defect. Run both commands from the checkout root. For example, in PowerShell, replace the test selector with your own before starting Patchsmith.

```powershell
$env:PS_VERIFICATION_GATE = "1"
$env:PS_ISSUE_REPRODUCER = "python -B -m pytest -p no:cacheprovider tests/test_parser.py::test_empty_input"
$env:PS_TEST_COMMAND = "python -B -m pytest -p no:cacheprovider tests"
```

Unset `PS_VERIFICATION_GATE` to restore the default. A blocked gated attempt follows existing rollback policy but does not start another outer attempt. Use a clean environment with caches outside the checkout. Verification hashes visible files, so generated files can cause a refusal and large repositories add I/O cost. Hidden paths are outside this check. A green result only covers the chosen checks.

## Bounded correction (2026-12-18)

With `PS_VERIFICATION_RECOVERY=1`, a native-editor completion with valid failing baseline evidence and exit-1 check failures gets one correction opportunity within the same attempt. Failed-check output is clipped to 1,200 characters per check. The conversation, repetition counters, token accounting and runtime are retained; only remaining turns are available. Both checks run again on the latest patch using the original baseline result. Exhaustion does not start another outer attempt. Missing evidence, infrastructure errors, test changes, HEAD changes and cancellation do not qualify. Aider does not support conversation continuation here and receives no correction opportunity.

The baseline is measured once, rather than replayed by temporarily undoing edits. This avoids extra workspace mutation; trusted commands and baseline specificity remain caller responsibilities. Test restoration and final HEAD checks still apply. Gate-disabled behavior is unchanged.

Explicit finish records its complete native tool group before recovery. Any additional calls in that response receive a skipped result and are not executed, preserving valid tool-call history on resume.

## Generated declarative cases (2026-12-18)

Opt in with `PS_VERIFICATION_GATE=1`, `PS_CASE_RUNNER`, `PS_CASE_CONTRACT`, and the usual `PS_TEST_COMMAND`. Leave `PS_ISSUE_REPRODUCER` unset. The owner configures a fixed command and describes its input/output contract. Before any edits, one model request produces exactly `{"input": string, "expected": string}` (4096 characters each). That request consumes one shared turn and tokens. Invalid responses stop the attempt. The exact serialized case stays in orchestrator memory outside the checkout and is reused after edits and correction.

The runner receives UTF-8 input on stdin, must exit zero, and must write only its result on stdout, without extra newlines. Stderr is captured separately for diagnostics and is never compared. Patchsmith compares exact UTF-8 output against expected. Nonzero exits, timeouts, invalid UTF-8 and output over 4096 bytes are infrastructure failures. Baseline must produce a genuine comparison mismatch; final output must match on a nonempty patch and the configured suite must pass. Existing restoration, HEAD and rollback guards apply.

Working example for a project with `app.py` exposing `normalize(text)`:

```powershell
$env:PS_VERIFICATION_GATE = "1"
$env:PS_CASE_RUNNER = 'python -B -c "import app,sys; sys.stdout.buffer.write(app.normalize(sys.stdin.buffer.read().decode(''utf-8'')).encode(''utf-8''))"'
$env:PS_CASE_CONTRACT = 'Input is plain text. Output is lowercase text with surrounding whitespace removed, without an added newline. Exercise the reported normalization defect.'
$env:PS_TEST_COMMAND = 'python -B -m pytest -p no:cacheprovider tests'
```

This first scope supports one string case, not generated programs, shell snippets, selectors or executable tests. The runner is trusted owner configuration: it must treat input as data and expose only the intended operation. It runs project code and is not a sandbox. Generated expectations can be wrong; review the contract and patch. No coverage or semantic correctness guarantee follows from a passing case. Output capture uses the existing temporary-file test machinery; output is validated after process exit rather than enforcing a disk quota. Case evidence is retained in memory only for this attempt, not persisted for later reproduction. Default v5 and the trusted reproducer path are unchanged.

## Case quality fixes (2026-12-18 pilot audit)

An audit of the first matched pilot found three product-side causes. Three of ten generated cases put Python source in `input`. One response exceeded the 4096-character bound with no chance to restate it. One valid case already passed on the unfixed program, so it could not show the defect. The prompt now asks for the literal stdin value and its exact expected output. It also asks for an input the unfixed program gets wrong, and says not to rely on behavior the contract does not state.

`PS_CASE_ATTEMPTS` (opt-in, 1 to 3, default 1) allows bounded regeneration, but only for an invalid response (malformed JSON, wrong fields, over-length strings, unpaired surrogates or tool calls) or a case whose baseline output already matches `expected`. Each try is a separate single-message request that consumes one shared turn and its tokens. Feedback states only the fixed reason for rejection. It never quotes the previous response, owner tests or expected outputs. Runner infrastructure failures, budget exhaustion and cancellation are never retried. After the last try the attempt stops, as before. Regenerations are logged as `case_regeneration` events.

Windows runners must read stdin and write stdout as bytes, for example `sys.stdin.buffer` and `sys.stdout.buffer`. Text mode decodes stdin with the ANSI code page under the minimal child environment and translates newlines, so exact comparisons fail. The pilot's own Docker launcher had this defect. It is fixed in that evaluation harness, not in the product.

## Stage 1: blind expectation agreement

See the README independent generated expectations section for `PS_CASE_VERIFY=1`. Agreement is required before baseline execution. Disagreement and malformed predictions consume the existing `PS_CASE_ATTEMPTS` allowance; transport errors and exhausted budgets fail closed. This uses a fresh request to the same model, not an independent correctness oracle. Contracts must not contain owner answers.

## Independent recovery control (2026-12-20)

Stock v5: leave PS_VERIFICATION_GATE unset. Trusted verification alone: set PS_VERIFICATION_GATE=1. Trusted verification with one bounded native recovery: set both to 1. Recovery is off unless the value is exactly `1`. Until 27 December 2026 it was on whenever the gate was on. The default changed because recovery added no passing patches in a [50-case repeat](https://github.com/icporcincula/porsync-research/tree/33611bf/docs/small-evals/trusted-recovery-repeat-2026-12-27). This control never enables the gate or relaxes verification, rollback, turn or token limits. Configure the trusted owner reproducer and tests as above.

Codex MCP startup normalizes empty PS_* environment values to unset for host templating compatibility. An empty recovery value leaves recovery off, both there and in direct execution. Explicit `0` and `1` survive host normalization. Manifest forwarding is configured, but actual desktop host forwarding still requires a live host check.
