# Simplify gotchas

Edge cases behind `/grumpy:simplify`'s rules. Each restates a rule the
command already gives, with the reason it exists.

- A metric with no tool available is `unmeasured`, not skipped and not
  invented. Reporting a confident-sounding number nobody actually computed is
  worse than admitting the gap.
- Some metrics need whole-function context, not just the diff hunk — a small
  edit can push a function over a threshold that was already close. Always
  read the full current function for anything you're scoring, not just what
  changed. (Whole *function*, not whole *file* — see "Context for changes
  inside large modules".)
- `any`/`unknown` findings do not apply to every language — say so rather
  than forcing a zero-relevance finding onto a codebase that has no such
  concept.
- The policy compares against the **merge base**, not the branch tip and not
  `origin/main`'s tip. A rebase moves the merge base and can change a
  verdict; that's correct, not a bug.
- A debt record is an exception with a reason, not a mute. It still renders,
  under **Excepted**, with the reason next to it.
- Never count lines by hand and label it measured. If the policy script
  didn't run, LOC is ⚪ and the verdict says why.
- Statuses come from the script. If a status looks wrong, the fix is a
  config change or a bug report against the script — not a hand-edited
  scorecard.
- Artifacts are keyed by branch, not by run. Write `simplify-agents.jsonl`
  fresh every time and write the JSON outputs through a temp file; a stale
  or half-written artifact under `.sharpen/grumpy/<branch>/` is how a verdict
  about last week's diff gets read as today's.
- A `summary.verdict` of `unmeasured` is the script refusing to certify
  nothing. Treat it like a dropped dispatch, not like a clean run.
