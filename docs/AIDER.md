# Patchsmith and Aider on 17 small fixtures

Aider with test feedback passed every recorded harder attempt. Patchsmith missed three. The November 2026 experiment gives no evidence of a Patchsmith speed or correctness advantage.

| Ten harder fixtures | Passed | Median attempt |
| --- | ---: | ---: |
| Aider, one shot | 18/30 | 11.25 s |
| Aider, test feedback | 30/30 | 19.25 s |
| Patchsmith, test feedback | 47/50 | 22.15 s |

All three passed their saved attempts on the seven easy fixtures. The 159 rows include repeats. Timing includes failed attempts and Aider process startup. It excludes final external checks and human review. Repeat counts and budgets differed.

## Recompute the table

Use Git and Python 3.12 in a new directory. No GPU, credentials or model download required.

```sh
git clone --filter=blob:none --sparse https://github.com/icporcincula/porsync-research.git evidence
cd evidence
git switch --detach bd4c926184f4d99b02438024ccf9c53e8993b7d6
git sparse-checkout set docs/patchsmith/comparison-2026-11-16
python -B docs/patchsmith/comparison-2026-11-16/analyze.py
```

The analyzer checks unique source rows, recalculates six groups and compares them with the saved summary. Its final line refers to a 68-attempt subset. Read the [full accounting](https://github.com/icporcincula/porsync-research/tree/bd4c926184f4d99b02438024ccf9c53e8993b7d6/docs/patchsmith/comparison-2026-11-16) and [configuration](https://github.com/icporcincula/porsync-research/blob/bd4c926184f4d99b02438024ccf9c53e8993b7d6/docs/patchsmith/comparison-2026-11-16/configuration.json).

The reported server was llama-server with the alias `qwen3.5:9b`. Exact weights and the running Patchsmith revision are unknown. The public rows support recalculating the aggregates. Missing workspaces, generated patches and traces prevent independent rescoring or exact inference replay. The experiment did not test the current alpha, Qwen4 on Basalt, MCP integration, or time to an accepted change.
