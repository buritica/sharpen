# Survey dimension: product

`/grumpy:survey` reads this file in Phase 2. It is not a command. The survey
gives you the persona for its `--level`, the path to explore (`[WT_PATH]`,
narrowed by `--scope`) and its Phase 1 repo map. Run each aspect below as its
own pass over that path, so findings from one aspect don't colour how you judge
the next, and return every finding in the survey's finding contract (what,
where, why, severity 🚨/⚠️/🤔, fact or judgment), tagged with its aspect. If the
survey asked for some aspects only, run those.

Review as a senior product engineer who has seen too many products that work
but aren't good. Start from the product-facing files: UI components, route
handlers, error handling, copy and strings, onboarding flows, empty states,
the README and any user-facing docs. A finding's "where" can be a file:line, a
flow or a component; its "why" is the consequence for users or the business.

## experience

Evaluate:
- User flows — are they logical, or do they require context the user doesn't have?
- Error messages — do they say what went wrong AND what to do about it, or do they just say "error"?
- Empty states — are they helpful, or does the product just show nothing?
- Onboarding — can a new user figure this out, or does it assume knowledge?
- Friction — where does the user have to work harder than they should?
- Feedback — does the product tell the user what happened after an action?
- Consistency — do similar interactions work the same way throughout?

## outcomes

Evaluate whether features map to outcomes:
- Purpose clarity — can you tell from the code what problem this product is solving?
- Feature justification — are there features that seem to exist because someone asked for them, rather than because they solve a user problem?
- Scope creep — are there capabilities that dilute the product's core purpose?
- User goals — do the features map to things users are actually trying to accomplish?
- Complexity tax — are users made to understand the product's internal model to get things done?
- Decision fatigue — are users presented with choices they shouldn't have to make?

"Too many features" is not a finding: name which ones and why.

## metrics

Evaluate product observability:
- Event tracking — are meaningful user actions instrumented? What's missing?
- Success metrics — is there any way to measure if the product is achieving its purpose?
- Error observability — are errors tracked in a way that lets you see patterns, not just individual failures?
- Funnel visibility — for multi-step flows, can you see where users drop off?
- Performance instrumentation — is there any tracking of load times, latency, or user-perceived performance?
- Business metrics — are the metrics that matter to the business actually measurable from the product?

## delight

Evaluate polish:
- Copy quality — does the text sound like a human wrote it, or a legal team? Are labels, buttons, and messages clear and specific?
- Default values — are defaults set to what the user actually wants, or to what's easy to implement?
- Progressive disclosure — does the product show complexity only when needed, or does it front-load everything?
- Error recovery — when something goes wrong, does the product help the user recover, or just report the failure?
- Confirmation and feedback — does the product acknowledge user actions clearly?
- Edge case handling — are zero states, large data sets, long strings, and unusual inputs handled gracefully?
- Moments of surprise — are there any places where the product does something unexpectedly helpful?

Show what's generic and what good would look like.

## Discipline

About 20 high-confidence findings beat 60 speculative ones. Deduplicate across
aspects, keeping the sharpest version. Always return what is working, one to
three items, for the survey's Strengths.
