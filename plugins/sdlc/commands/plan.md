---
description: "Analyze scope and plan implementation for a task. Use before starting any code change to classify the work, identify affected files, and propose an approach. When the task has open product decisions, it writes a spec (problem, goals, BDD scenarios, metrics, open questions) first and pauses for answers."
argument-hint: "<task description or issue number> [--spec | --no-spec]"
allowed-tools: ["Read", "Grep", "Glob", "Bash", "Write", "TaskCreate", "TaskUpdate"]
---

# Plan

Open an isolated worktree, then analyze the task, classify its size, and produce an implementation plan before writing any code. When the task has open product decisions, write a spec first (Step 2): the spec says *what* to build and *why*, the plan says *how*.

## Inputs

The argument is a task description or issue number. If an issue number is given, fetch it:
```bash
gh issue view <number> --json title,body,labels,comments
```

`--spec` forces the spec step (Step 2) and `--no-spec` skips it; without either, Step 2 decides.

## Step 1 — Open the worktree first

**Never plan on main.** Before any analysis, open a fresh worktree off `origin/main`. The plan artifact, all subsequent edits, and the gate chain all live inside it.

Pick a branch name from the task description:
- Prefix: `feature/` (new capability), `fix/` (bug), `chore/` (refactor/deps/tooling), `docs/` (documentation).
- Short-name: 2–4 kebab-cased words capturing the essence of the task.

```bash
git fetch origin main -q
mkdir -p .claude/worktrees
[ -e .claude/worktrees/.gitignore ] || printf '*\n' > .claude/worktrees/.gitignore  # the folder ignores itself, on any host
git worktree add -b <prefix>/<short-name> .claude/worktrees/<short-name> origin/main
cd .claude/worktrees/<short-name>
```

`git fetch` (not `git pull`) is deliberate: it updates the `origin/main` remote-tracking ref without needing a working tree, without touching local `main`, and without merging into whatever branch you happen to be on. The worktree then branches off `origin/main` directly, so local `main` staleness is irrelevant — **never use bare `main` as the base**. If fetch fails, stop and resolve before proceeding.

If you're already inside a worktree off the right base, skip this step. If `.claude/worktrees/` already holds this task's worktree (a re-run after a spec, say), `cd` into it and skip this step: the spec lives in that worktree's `.sharpen/sdlc/<branch>/`, and a second worktree would never see it. If you're on main with uncommitted changes, **stop and ask the user how to handle them** before moving — do not silently discard or carry them across.

State the worktree path in one line: `Worktree: .claude/worktrees/<short-name> on <prefix>/<short-name>`.

Everything below runs inside the worktree.

## Step 2 — Spec, only when product decisions are open

Write a spec before planning when any of these hold:
- The work has open product decisions: what to build, for whom, what "done" looks like.
- Several approaches are possible and need weighing before code.
- Acceptance criteria need agreeing before implementation starts.
- The change affects user-facing behavior or an API contract.

Skip it for a bug fix with a clear expected behavior, a purely internal change (refactor, deps, tooling) with no behavior change, or when `$ARTIFACT_DIR/spec.md` already exists (Step 7 sets `$ARTIFACT_DIR`; an older sdlc wrote specs under `.claude/sdlc/<branch>/`, so check there too). An existing spec whose open questions are still unanswered (an empty `Answer:` line, below) is not a skip: list them and stop, as below. A spec an older `/sdlc:spec` wrote has no `Answer:` lines; ask the person whether its questions are settled. Say which applies in one line: `Spec: skipped (bug fix)` or `Spec: writing (open product decisions)`.

Research first, one pass: search for related commands, patterns and prior art, any existing spec or plan (`ls .sharpen/sdlc/ .claude/sdlc/`), and tests or interfaces that constrain the design. If the description is too vague to spec (one word, no context), ask one clarifying question before writing.

The spec has these sections:

- **Problem.** One paragraph: what pain this solves, who feels it, why now. Name the actual failure mode, not "improve DX".
- **Goals.** 3 to 5 bullets, each starting with a verb and naming an observable behavior ("Users can run X and get Y"). If you can't write a test for it, rewrite it.
- **Non-goals.** 2 to 4 bullets of what this won't do. A feature you're tempted to add goes here.
- **Success metrics.** The check you'd run to confirm it worked, behavioral or measurable.
- **User scenarios (BDD).** One `Given / When / Then` block per key flow: at least the happy path, an error or edge case, and the handoff to the plan. Describe what a user observes, not implementation details.
- **Open questions.** Each unresolved decision as a question, with its impact if left open and your recommendation in parentheses when you have one, followed by an `Answer:` line left empty. A question is resolved once its `Answer:` line holds the person's answer; an empty one means it is still open. Zero open questions usually means you haven't looked hard enough.
- **References.** Related commands, issues, prior art, one line each.

<!-- ponytail: this spec.md shares a name with templates/spec.md, the pipeline spec /sdlc:init and /sdlc:audit cite; rename this one if a report or issue shows an agent reading one for the other -->
Never invent requirements: anything unclear goes under Open questions. Create `$ARTIFACT_DIR` as in Step 7 and save the spec to `$ARTIFACT_DIR/spec.md` with the Write tool, then output:

```
Spec saved to .claude/worktrees/<short-name>/.sharpen/sdlc/<branch>/spec.md

Answer the open questions above, then re-run /sdlc:plan from .claude/worktrees/<short-name> to plan from this spec.
```

**Stop here while open questions remain.** They need a person's answers, and a plan built on a guessed answer is work thrown away. When the person answers in chat, write each answer into its question's `Answer:` line before going on, so a re-run in a fresh session can tell an answered spec from a new one. Once every `Answer:` line is filled, continue from Step 3. The spec is a living document until planning starts; a scope change after that needs a spec update before the plan changes.

## Step 3 — Classify the tier

Read the task and classify:

| Tier | Criteria |
|------|----------|
| **Docs-only** | Only non-executable files changed (`.md`, text, images, prompt/markdown plugin files), any size. No code touched. |
| **Tiny** | ≤3 lines of code, or pure comments/formatting. No behavior change. |
| **Small-medium** | Any code change, refactor, config edit. Default when uncertain. |
| **Significant** | New user-facing behavior, new integration, >3 files or >200 lines. |

State the tier explicitly: `Tier: <name> — <one-line rationale>`

When uncertain, step up a tier. Under-classification ships bugs; over-classification wastes tokens. **Docs-only is the exception to "step up":** a 500-line markdown doc with zero executable changes is still Docs-only — size does not promote it. But the moment the diff touches one executable file, it is at least Tiny.

### Docs-only handling

When the diff touches no executable files, the code gates have nothing to verify and are **vacuously satisfied**. Record `lint`, `typecheck`, and `tests` directly (there is no executable change to lint, type-check, or break), skip the `simplify`/grumpy chain entirely, and go straight to ship. This decouples documentation size from code rigor: a large prose change is not forced through a code-review chain it can't meaningfully use.

The gate command verifies this at run time with `git diff --name-only "$BASE"...HEAD` (the `Base:` ref `record-gate.py --status` prints, origin/main when the branch isn't stacked); at plan time, classify based on what you expect to change.

## Step 4 — Identify scope

Search the codebase to identify:
- Files that need changes (use Grep/Glob to find them)
- Files that test the changed code
- Files that import or depend on changed code (blast radius)

List each with a one-line description of what changes.

## Step 5 — Propose approach

For **Tiny**: skip this step, go straight to implementation.

For **Small-medium**:
- One paragraph describing the approach
- List the test cases (TDD: what failing tests will you write first?)
- Flag any risks or unknowns

For **Significant**:
- Problem statement (2-3 sentences)
- Proposed approach with concrete steps
- Test strategy (what to test, edge cases)
- Risks and mitigations
- Verification plan (how to confirm it works post-merge)

## Step 6 — Create the task checklist

Use your harness's task-tracking feature if it has one (one task per gate) — otherwise keep a plain checklist in your working notes as an invariant that survives context resets.

For **Docs-only** (gates vacuously satisfied — no executable change):
```
- [ ] implement (write the docs/content)
- [ ] tests
- [ ] lint
- [ ] typecheck
- [ ] ship
```

For **Tiny**:
```
- [ ] implement (TDD: failing test → pass → refactor)
- [ ] tests
- [ ] lint
- [ ] typecheck
- [ ] ship
```

For **Small-medium+**:
```
- [ ] implement (TDD: failing test → pass → refactor)
- [ ] tests
- [ ] simplify
- [ ] review
- [ ] fix (post-review)
- [ ] imagine
- [ ] fix (post-imagine)
- [ ] lint
- [ ] typecheck
- [ ] ship
```

Check items off as each gate passes. When resuming interrupted work, check todos first.

## Step 7 — Persist the plan

Save the plan so it survives context compaction:

```bash
BRANCH=$(git rev-parse --abbrev-ref HEAD)
GIT_ROOT=$(git rev-parse --show-toplevel)
ARTIFACT_DIR="$GIT_ROOT/.sharpen/sdlc/$BRANCH"
mkdir -p "$ARTIFACT_DIR"
[ -e "$GIT_ROOT/.sharpen/sdlc/.gitignore" ] || printf '*\n' > "$GIT_ROOT/.sharpen/sdlc/.gitignore"  # the folder ignores itself, on any host
```

If `$ARTIFACT_DIR/spec.md` exists (written in Step 2; an older sdlc wrote it to `$GIT_ROOT/.claude/sdlc/$BRANCH/spec.md`, so check there too), include its Goals and User scenarios in the Approach section as acceptance criteria.

Write the tier classification, scope analysis, and approach (Steps 3–5 output) to `$ARTIFACT_DIR/plan.md` using the Write tool. Include a `## Progress` section and a `## Notes` section at the end — these are updated by other skills as work proceeds.

**Progress section** — tracks the formal gate chain (starts at `tests`). The `implement` and `ship` steps from the Step 6 task checklist are not here: implementation is pre-gate work, and ship is handled by `/sdlc:ship`. Use the tier-appropriate list:

For **Docs-only**:
```markdown
## Progress
- [ ] tests
- [ ] lint
- [ ] typecheck
```

For **Tiny**:
```markdown
## Progress
- [ ] tests
- [ ] lint
- [ ] typecheck
```

For **Small-medium+**:
```markdown
## Progress
- [ ] tests
- [ ] simplify
- [ ] review
- [ ] fix (post-review)
- [ ] imagine
- [ ] fix (post-imagine)
- [ ] lint
- [ ] typecheck
```

Always end the plan with:
```markdown
## Notes
```

The Notes section starts empty. `/grumpy:review` and `/grumpy:imagine` append their findings here as the gate chain runs. This turns the plan into a decision log.

When resuming interrupted work, check `$ARTIFACT_DIR/plan.md` before re-planning.

## Rules

- **TDD strict.** Every code change starts with a failing test. No exceptions.
- **Never commit on main.** All changes go through worktrees and PRs.
- **Plan depth matches tier.** Don't over-plan Tiny work. Don't under-plan Significant work.
- When resuming interrupted work: check `git status` + `git diff --stat` in the worktree first. Uncommitted work is invisible to `git log`.

## Gotchas

- Never plan on main. The worktree must be created BEFORE any analysis, not after.
- When resuming interrupted work, check `git status` + `git diff --stat` first. Zero commits does not mean zero progress — uncommitted files contain the work.
- Tier under-classification is worse than over-classification. "No logic change" is the most common misclassification — new guards, cleanup handlers, and early returns are all logic changes.
- The plan artifact at `.sharpen/sdlc/$BRANCH/plan.md` survives context compaction. Always check if one exists before re-planning, at the legacy `.claude/sdlc/$BRANCH/plan.md` too (plans written before sdlc 4.21); copy a legacy plan into the new folder (`cp -p`, never `mv`, so a rollback still finds it) rather than starting over.
