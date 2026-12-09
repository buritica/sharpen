# Model fallbacks and `--max-tier`

For `/grumpy:fix` Step 3, "Model routing", when `models.yaml` can't be read, a
dispatch is rejected for its model, or `--max-tier` was passed.

The map decides the model. Only if it can't be read, **say so in the
summary and the fix.md header** ("models.yaml unreadable — used fallbacks")
and use these fallback aliases: `exec-trivial` → `haiku`, `exec` → `sonnet`,
`analysis` → `opus`. If a dispatch is rejected for the model itself (an
unknown or unavailable alias, such as a bad `native` in a repo pin), retry it
once on that role's fallback alias and name the rejected alias in the summary
and the fix.md header. A rate-limit or capacity error is not a rejection:
retry on the same model. The fallback retry is not the finding's escalation.
If the fallback is rejected too, the task's findings are blocked (`model
rejected`).

`--max-tier <role>` **clamps** routing to that ceiling (order:
`exec-trivial < exec < analysis`). `--max-tier exec` forces everything to
Sonnet-or-cheaper; only escalation (the ladder in `skills/fix/references/failed-findings.md`) may exceed it, by one rung, once
per finding. Default: no clamp — route by hint.
