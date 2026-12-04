# Context for changes inside large modules

For `/grumpy:simplify` (and its measurement agents) when a changed file is
over the healthy size target.

When a changed file is over the healthy size target, do not let any agent
(or yourself) "read the whole file for context" and call that a review.
An 8,000-line file is not a coherent unit of ownership, and a context window
big enough to hold it does not make it one. Scope the context to the changed
boundary:

- the diff itself, and the full bodies of the functions it touches;
- direct callers and callees of those functions;
- the public types and invariants at that boundary;
- the tests that exercise it;
- a compact dependency map (what this seam imports, what imports it).

That is enough to assess the extraction seam and the blast radius — which is
what matters. Context-window size is never a waiver for file structure. If a
PR pulled a boundary out of a monolith and shrank it, the policy will say
`improved`; your job is to check the boundary is real, not to grade the
monolith.
