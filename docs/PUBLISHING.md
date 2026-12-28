# Publishing Patchsmith

The public source is [icporcincula/patchsmith](https://github.com/icporcincula/patchsmith). Users can install it directly with `hermes plugins install icporcincula/patchsmith --enable`.

## Merge source changes

Open a pull request to `main`. The offline checks run on Windows and Linux. The maintainer reviews the change and merges manually after both checks pass. GitHub auto-merge is disabled.

## Check the release identity

Set the version in `.codex-plugin/plugin.json`, `.claude-plugin/plugin.json` and `plugin.json` to the new tag without the leading `v`. Never reuse a published tag. Hermes uses its own catalog pin and version.

Development manifests may be ahead of the published desktop test target. In the release PR, update the README release link, desktop target, clone and switch commands together. Replace the previous SHA with instructions to compare HEAD to the tag if the new commit is not known yet.

Before tagging, run the following with the proposed tag (PowerShell example).

```powershell
$env:PATCHSMITH_RELEASE_TAG = "v0.4.0-alpha.3"
python -B -m pytest tests/test_release.py -q
Remove-Item Env:PATCHSMITH_RELEASE_TAG
```

Tag CI repeats this check. Publish only after both OS checks pass. Verify a fresh install and a reinstall in a disposable Codex profile (`CODEX_HOME`), then a fresh install in a disposable Claude Code profile (`CLAUDE_CONFIG_DIR`). Run each README command exactly as written; the Claude Code marketplace source must be `./`, not `.`. Both hosts must show the tag's version. In the release PR, change the README version table row `main`, unreleased to the new tag. Copy the tested commands and resolved SHA into the release notes and update the tester issue.

## Pin the Hermes catalog entry

Update `catalog-entry.yaml` to the full SHA of the verified source commit. Keep the catalog-only update in a separate commit so the source SHA is immutable. If both commits travel in one pull request, use a merge commit so the pinned source revision remains in `main` history.

Check that the pin is reachable from the published branch before submitting the entry upstream:

```sh
git fetch origin main
git merge-base --is-ancestor <source-sha> origin/main
```

Submit the entry through the Hermes plugin catalog contribution process. The catalog revision changes when a new source revision is selected for review.
