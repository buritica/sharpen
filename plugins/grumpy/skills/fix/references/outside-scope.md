# A Critical or diff-caused finding outside this branch's files

For `/grumpy:fix`, "This branch's files", when a 🚨 Critical finding, or a
finding this diff caused, needs a fix in an existing file that is not in
`$SCOPE`.

A finding whose fix would modify an existing file outside `$SCOPE`, for a
problem this diff did not cause, is new capability, not fixed here. The
exception is a 🚨
Critical, and any finding this diff caused in a file it didn't touch (a
caller left stale by a signature change, say): those are fixes, never new
capability (Step 1a), so ask the person whether to fix it here or in the
branch that owns the file first; on an unattended run, fix it here. A finding
fixed here this way is exempt from the revert (the scope check before the Step 4 commit), and the summary names its
file as outside the diff. When the person says to fix it in the owning branch,
list it under the summary's and the report's **Blocked elsewhere** block with
that branch. For a Critical, this run writes no receipt (Step 6), so gates 4
and 6 stay open until that fix lands, this branch is restacked on it, and fix
runs again. The gate chain does not read fix.md, so the missing receipt is
what holds the gate.
