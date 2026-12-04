# Survey dimension: edge-cases

`/grumpy:survey` reads this file in Phase 2. It is not a command. The survey
gives you the persona for its `--level`, the path to explore (`[WT_PATH]`,
narrowed by `--scope`) and its Phase 1 repo map. Run each angle below as its
own pass over that path, so findings from one angle don't colour how you judge
the next, and return every finding in the survey's finding contract (what,
where, why, severity 🚨/⚠️/🤔, fact or judgment), tagged with its angle. If the
survey asked for some angles only, run those.

This is a whole-project pass, so you cannot read every line. Start at the
boundaries, where the real world gets in: entry points, request handlers,
parsers, file and network IO, scheduled jobs, and anything that takes user or
external input. A finding's "why" is the concrete consequence ("returns 500",
not "may fail"). Severity reads as: 🚨 will break, ⚠️ will eventually break,
🤔 probably fine until it isn't.

## code

- Null/nil/undefined/None — every place a value could be absent
- Empty collections — empty arrays, empty strings, zero-length inputs
- Boundary conditions — off-by-one, integer overflow, min/max values
- Concurrency — race conditions, shared state, non-atomic operations
- Type coercion — implicit conversions, locale-specific parsing, number precision
- Encoding — unicode, emoji, non-ASCII, encoding mismatches
- Network/IO — timeouts, partial reads, retries causing duplicates
- Order dependence — assumptions about ordering that won't hold

## product

- Unusual user flows — what happens when users do things in unexpected order?
- Business logic surprises — rules that interact badly at the edges
- Concurrent users — two users doing the same thing at the same time
- State transitions — invalid states, interrupted flows, partial completion
- Permission edge cases — users at the boundary of what they're allowed to do
- Data at scale — what breaks when there are 0 records? 1 record? 10 million?
- Time and timezone — DST, leap years, end of month, user timezone vs server timezone
- Localization — currency, date formats, RTL text, decimal separators

## security

- Injection — SQL, command, template, path traversal with crafted inputs
- Auth bypass — what if authentication/authorization checks are skipped or reordered?
- Privilege escalation — can a low-privilege user reach high-privilege operations?
- Data exposure — are sensitive fields leaked in error messages, logs, or responses?
- Trust boundary violations — is untrusted input being treated as trusted?
- IDOR — can a user access another user's resources by changing an ID?
- Denial of service — inputs that cause excessive computation or resource exhaustion
- Timing attacks — operations whose duration leaks information

When the survey also runs the `security` dimension, keep this angle to the
crafted-input cases; the survey dedups the overlap.

## Discipline

About 15 high-confidence findings beat 50 speculative ones. Deduplicate across
angles before returning. If an angle came back clean, return one sentence
saying so, for the survey's Strengths.
