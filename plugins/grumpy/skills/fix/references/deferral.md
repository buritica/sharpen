# Deferral: eligibility and `ponytail:` markers

For `/grumpy:fix` Step 1b, which reads this before it defers any finding.

Not every finding gets fixed or asked about — some get **deferred**: left in
place with a `ponytail:` comment marking the ceiling and the trigger for
revisiting it, borrowed from the [ponytail](https://github.com/DietrichGebert/ponytail)
convention. This replaces silently dropping Optional findings and gives them
a home at the line instead.

**Eligibility is fixed, not a judgment call you make per finding:**

| Finding (severity / `FACT` tag) | Deferrable? |
| --- | --- |
| 🚨 Critical, any `FACT` | Never. Stays in Auto-fix for Step 2/3. |
| ⚠️ Serious, `fact` | Never. Stays in Auto-fix for Step 2/3. |
| ⚠️ Serious, `judgment`, aspect/domain names a taste call in performance, simplification, UX, observability, logging, metrics, or concurrency — review.md's `simplify` ASPECT, or imagine.md's `ux-observability`, `logging-gap`, `metric-gap`, `rate-limit`, or `concurrency` DOMAIN, or a sub-agent's own equivalent free-form tag for the same concern | Deferrable if a trigger can be named (below) — **and an issue must be filed or offered** (Step 1c). Never defer a Serious finding silently. If no trigger can be named, it stays in Auto-fix — a Serious finding with no valid deferral gets fixed, never left open with nothing. |
| ⚠️ Serious, `judgment`, any other aspect/domain | Never. Stays in Auto-fix for Step 2/3. |
| 🤔 Questionable, any `FACT` | Deferrable if a trigger can be named. If not, it stays in Optional for Step 5 to ask about — a Questionable finding with no trigger is not an error, it just isn't a deferral. |

Never defer a finding that touches correctness, security, data loss, or a
trust-boundary validation, regardless of what this table says — those get
fixed or they get a human's eyes, not a comment. If the rendered finding
carries no `FACT`/judgment tag at all (older reports predate this), treat it
as `fact` and do not defer it.

For each finding eligible per the table above, write a one-line comment
immediately above the finding's site, in the file's own comment syntax
(`#`, `//`, `--`, `<!-- ... -->`), naming the ceiling and an **observable
trigger** — a number, a metric, a condition someone can check later.
"Later" is not a trigger and is not a valid deferral.

```
# ponytail: full table scan, add an index when accounts pass 10k
# ponytail: global lock, per-account locks if p99 exceeds 200ms, see #142
```

**Deferring more than one finding in the same file**: process that file's
findings in descending line-number order (bottom of the file first). Each
inserted comment shifts every later line in the file down by one — deferring
top-to-bottom would make the second marker's `file:line` stale the moment
the first one is written. Re-resolve each finding's anchor against the
file's *current* content immediately before writing its marker, the same
rule Step 3's fix sub-agents follow for their own edits — don't trust the
line number the review reported once a prior marker in this same file has
already shifted it.

Track each deferred finding (file:line — re-resolved, not the original — the
marker text, and whether an issue was filed) for the Step 2 summary and the
persisted report in Step 4b, tagged with its **original severity**
(Serious/Questionable) so a reader can tell a required-but-missing issue
from an intentionally unfiled one.
