# Filing issues (`--file-issues`)

For `/grumpy:fix` Step 1c (and Step 1a's new-capability filing, which uses the
same dedupe, label and failure handling).

Detect `--file-issues` in `$ARGUMENTS` (no value, a bare flag). This only
matters for findings Step 1b deferred or Step 1a sorted as new capability — it
is not a general-purpose issue filer. Below, "deferred" covers both, except
where a step names the new-capability difference.

```bash
command -v gh >/dev/null 2>&1 || { echo "gh not found — skipping issue creation, findings go under ## Would file"; }
```

If `--file-issues` was NOT passed, or `gh` is unavailable: do not file
anything. Every deferred finding still gets a `## Would file` entry in the
Step 4b report with a ready-to-paste title and body, so nothing is lost —
just not filed automatically.

If `--file-issues` WAS passed and `gh` is available:

0. **One-time label guard**, before the first issue of this run: `gh label
   create` errors on a label that doesn't exist yet, and `gh issue create
   --label` errors if the label isn't there — so a fresh repo's first
   `--file-issues` run would fail outright without this.
   ```bash
   gh label list --search grumpy --json name -q '.[].name' | grep -qx grumpy \
     || gh label create grumpy --color 5319e7 --description "Deferred by /grumpy:fix" 2>/dev/null || true
   ```

For each finding that requires or benefits from an issue (every Serious
deferral is required; a Questionable deferral is optional — file it too if
it's the kind of thing worth tracking, skip trivial ones; every
new-capability finding is filed):

1. **Dedupe first**, without relying on GitHub's search-string tokenizing
   (`:` and `/` are query syntax there, not literal characters, so
   searching a raw `file:line` string is unreliable in both directions —
   it can miss a real prior issue or match an unrelated one). List and
   compare client-side instead:
   ```bash
   gh issue list --state open --label grumpy --json number,title
   ```
   If any returned title contains this exact `file:line`, skip creation and
   record that issue's number instead. Do this comparison once per finding,
   against a single list call cached for the whole run — not once per
   finding — since the list doesn't change between findings in the same
   invocation.
2. **Create** with one label and a fixed body shape:
   ```bash
   gh issue create \
     --title "grumpy: <one-line finding summary> (<file>:<line>)" \
     --body "$(cat <<'EOF'
   ## Deferred finding from /grumpy:fix

   **Severity:** <CRIT/WARN/NOTE, but only WARN/NOTE ever reach here>
   **Confidence:** <fact/judgment>
   **Aspect/domain:** <aspect or domain tag>
   **Location:** <file:line>
   **Branch:** <branch>
   **Date:** <date>

   ### Finding
   <full finding text>

   ### Deferred as
   <the exact ponytail: marker text written at the site>
   EOF
   )" \
     --label "grumpy"
   ```
   For a new-capability finding, use the `grumpy (new capability):` title
   prefix, head the body `## New capability from /grumpy:fix`, and replace
   the `### Deferred as` section with `### Why it is out of scope` (why this
   branch didn't set out to build it); it has no marker.
   If this fails (auth expired, network, rate limit): the finding stays
   deferred (the marker is already written and stands on its own) or
   recorded as new capability, but it
   does **not** silently drop the issue requirement — record it in the Step
   4b report's `## Would file` section with the failure reason, exactly as
   if `--file-issues` had never been passed for that one finding. A Serious
   deferral that required an issue and didn't get one must be visibly
   marked as such, not indistinguishable from one that succeeded.
3. Print each created (or matched-existing) issue URL, and record the number
   against that finding for the marker text (append `, see #N` to the marker
   already written in Step 1b; a new-capability finding has none) and the
   Step 4b report.
