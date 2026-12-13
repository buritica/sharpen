# rootstock

This file is canonical for every agent host. `CLAUDE.md` is a one-line
`@AGENTS.md` import.

Shared TypeScript capabilities that mycel, compass and dian-tax-rag adopt.
The plan, phases and frozen contracts live in the brain vault at
`projects/rootstock/` (RFC + execution plan). Read the execution plan
before starting a wave.

## This repo is PUBLIC

- Never commit consumer data: no corpus text, no DB rows, no real queries,
  no people's names or emails, no internal hostnames or IPs, no prompts
  copied verbatim from a consumer. Fixtures are synthetic and written
  for the test at hand.
- Never commit secrets, tokens, or `.env` files.

## Code rules

- Bun-native TypeScript, no build step, exported through `package.json`
  `exports` subpaths. `import type` for type-only imports
  (`verbatimModuleSyntax`).
- Every dependency is injected: SQL client (the tagged-template subset that
  postgres.js and `Bun.SQL` share), `fetch`, clock, logger, randomness.
  No `process.env`, no `console` (biome enforces `noConsole`).
- Code here is rootstock's, never a consumer's identity. Generic mechanisms
  that started in compass ship as primitives that take every policy value as
  a parameter; compass keeps its own values, wording and vocabulary.
  `src/hygiene.test.ts` fails on consumer internals and on compass's name.
- Behavior that differs between mycel and dian is a named **profile**, never
  a flag soup. Phase 1 profiles reproduce each consumer's current behavior
  byte-for-byte. The neutrality proof is the consumer repo's own goldens,
  so a profile is not done until a consumer PR shows its goldens unchanged.
- Peer dependencies for anything a consumer also loads (better-auth, ai,
  zod, MCP SDK) so there is exactly one copy at runtime.

## Releases

Bump `version` in `package.json` on main, then tag `vX.Y.Z` on that commit.
`release.yml` publishes the tag to npm as `@buritica/rootstock` through npm
trusted publishing (no tokens); it refuses a tag that does not match
`package.json`. Tags are immutable (repo ruleset), so a bad release is fixed by
a new version, never a moved tag. Consumers exact-pin the npm version and
install with `--frozen-lockfile`. While on 0.x, a breaking change bumps the
minor version and says so in the tag message.

### Docs discipline

A PR is not done until its docs are. Reviewers and gates treat a missing doc
change like a failing test.

`CHANGELOG.md` is the one home for release notes. `bun scripts/release-notes.ts
X.Y.Z` prints a version's section; the tag message and the GitHub release body
are made from that output.

- A PR that changes what a consumer sees (a new export or subpath, a
  behaviour change, a migration, a new peer) adds a line under
  `## Unreleased`.
- The version-bump PR renames `## Unreleased` to `## X.Y.Z (YYYY-MM-DD)` and
  makes it a real note: one summary line, **Who should upgrade**, and
  `Breaking` and migration notes, each said explicitly even when the answer
  is none. `scripts/release-notes.test.ts` fails CI when `package.json`'s
  version has no section, and when a section from 0.22.0 on lacks the
  **Who should upgrade** line or a word on what breaks.
- The tag's message is that section (the release workflow tags the bump commit
  with it), and the GitHub release takes the same text. A bump tagged by hand
  uses `bun scripts/release-notes.ts X.Y.Z > notes.txt && git tag -a vX.Y.Z
  --cleanup=verbatim -F notes.txt <bump sha>`: git's default cleanup deletes
  the `###` headings. Tags up to v0.22.0 predate this rule and carry shorter
  messages.
- Any PR that changes a public surface (an export, a subpath, an event or
  error code, a config key, a migration, a peer range) updates the README
  (its Capabilities row, `next` until released), this file when a rule
  changes, and the affected docs (`docs/target.md` for the target layers) in
  the same PR.
- When code moves here from an app, that app's adoption PR updates its
  "Shared code from rootstock" table.

## Agents

Build agents run review/simplify passes inline, never spawn agents, never
wait on other agents, never merge, never push to main. If blocked, return the
blocker.

<!-- sdlc:begin -->
<!-- rendered by sdlc 4.13.0 from templates/agents-sdlc.md; `agents_md.py --check` reports drift -->
## SDLC

Managed by `/sdlc:init` between the `sdlc:begin`/`sdlc:end` markers — re-running init updates this block and nothing else. Repo rules go outside the markers, in this file. `CLAUDE.md` includes this file via `@AGENTS.md`; hosts that read `AGENTS.md` directly (Codex, Gemini, Cursor, Copilot) get the same contract.

### Lifecycle
- `/sdlc:plan` before any code. It opens a worktree off `origin/main` — never work on `main` — on a `<prefix>/short-name` branch (`feature/`, `fix/`, `chore/`, `docs/`) and writes `.claude/sdlc/<branch>/plan.md`.
- `/sdlc:spec` only when there are open product decisions. Skip for a bug fix.
- `/sdlc:gate` before every PR. Gates run in order; fix failures before advancing; a code change after the chain completes resets it.
- `/sdlc:ship` pushes, opens the PR, and squash-merges once CI is green.

### Gates
- Tiers: **tiny** (≤3 lines, no behavior change), **small-medium** (any code change — the default), **significant** (new behavior, new integration, >3 files or >200 lines). A docs-only diff (no executable files) uses the `tiny` cycle; its tests/lint/typecheck gates are vacuously satisfied — say that you classified it docs-only.
- The `sdlc` hook arms a small-medium cycle on the first commit to a branch and blocks `gh pr create` until every gate is recorded. For docs-only or trivial changes run `/sdlc:gate --init tiny` **before** the first commit.
- Gates 2–6 are `/grumpy:simplify`, then `/grumpy:review` → `/grumpy:fix` → `/grumpy:imagine` → `/grumpy:fix`. Run the skills; reviewing the diff in your head records nothing.
- Never record a gate you did not run. Gates 2–6 can only be stamped by their skills.

### Commands
- test: `bun test`
- lint: `bun run lint`
- format: `bun run format`
- typecheck: `bun run typecheck`
- CI runs the same commands; `ci-pass` is the single required check on `main`.

### Pull requests
- Title: conventional-commit prefix (`feat`, `fix`, `chore`, `docs`, `refactor`) with a scope, under 70 characters.
- Body: `## Summary` and `## Verification`; `Closes #N` when an issue exists. (Consumer repos that run a post-merge confirmation window own that in their own `.claude/skills/sdlc/SKILL.md` overlay — generic sdlc does not mandate one.)
- Squash merge only. Never force-push `main`. Never bypass hooks (`--no-verify` and friends are forbidden; fix the failure or ask).

### Artifacts (gitignored)
- `.claude/sdlc/<branch>/` — plan and spec. `.claude/grumpy/<branch>/` — review, imagine, simplify reports.
- `.sharpen/data/` — gate state, shared across worktrees. `.sharpen/simplify.json` is the one committed file under `.sharpen/` (the simplify policy config), when present.
<!-- sdlc:end -->
