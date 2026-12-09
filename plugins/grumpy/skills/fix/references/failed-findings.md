# Failed findings: undo, retry one rung up, or block

For `/grumpy:fix` Step 3, "Verify + escalate", once a finding in the current
wave has failed.

**Undo, before any retry.** For each failed finding, undo its edits by
content: in the current file, replace each edit's after text with its before
text, and delete any file it created. If an after text no longer occurs
exactly once (a later edit overlapped it), the edits can't be separated.
After an undo, the file must differ from this wave's pre-task copy only by
the passed findings' listed edits. If it doesn't, or the edits can't be
separated, restore the whole file from the copy taken before the finding's
first attempt (the earliest wave that edited the file). A failed attempt is
thrown away, never stashed: a finding that is not fixed leaves nothing in
the tree, and a new untracked file no passing finding lists is deleted
before the commit.

After a whole-file restore, the next wave's fixer for that file gets the
restored file, the good findings' recorded edits to reapply, and the failed
findings to retry (one rung up, as usual); each finding then lands by that
wave's result. The file goes under `## Uncertain`, with each finding it held,
its severity, and which were good, only when that wave can't settle it or no
retry is possible. With no retry, reapply the good edits yourself from their
recorded edits, re-check them, and list under Uncertain only what doesn't
apply cleanly.

## The escalation ladder

The ladder is the map's `escalation` list, `exec-trivial < exec < analysis`;
`analysis` is the ceiling. The `survey` role is not a rung. If two rungs
resolve to the same alias (an override pinned `analysis` to `sonnet`, say),
escalating between them changes nothing: treat it as having no higher rung,
and report the finding as blocked instead of spending the escalation.

Escalation is **one rung, once, per finding** (`exec-trivial`→`exec`→
`analysis`); there is no unbounded climb. Retry a task's failed findings in
one fixer at the next rung, as the next wave, leaving the findings that
passed as they are. Give it the already-undone file and, per failed
finding, its first attempt's edits and why it failed, so the stronger model
doesn't repeat the weaker one's mistake. A finding that fails again after
its retry, or failed at `analysis`, or has no distinct higher rung, is
**blocked**: undone as above and human-required. Its `## Not fixed` line's
`why` names the cause: `no report` (crash, timeout, empty), `bad report`
(misnumbered, or missing edits), `not fixed: <fixer's reason>`, `accept
failed`, `hunk read failed` or `model rejected`.
