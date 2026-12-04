# Survey dimension: architecture

`/grumpy:survey` reads this file in Phase 2. It is not a command. The survey
gives you the persona for its `--level`, the path to explore (`[WT_PATH]`,
narrowed by `--scope`) and its Phase 1 repo map. Run each aspect below as its
own pass over that path, so findings from one aspect don't colour how you judge
the next, and return every finding in the survey's finding contract (what,
where, why, severity 🚨/⚠️/🤔, fact or judgment), tagged with its aspect. If the
survey asked for some aspects only, run those.

## structure

Evaluate:
- File and folder organization — does the structure communicate intent or just accumulate?
- Module boundaries — are there clear boundaries or is everything dumped in one place?
- Separation of concerns — is business logic mixed with infrastructure, presentation, or configuration?
- Naming — do file and directory names tell you what's inside without opening them?
- Entry points — can you tell where the application starts and how it flows?

Read the project structure and sample key files. "The structure is messy" is
useless: name what's wrong and where.

## coupling

Evaluate:
- Dependency direction — do high-level modules depend on low-level modules, or is it backwards?
- Circular dependencies — are there files or modules that import each other?
- God modules — is there one file that everything imports? How many dependents does it have?
- Leaky abstractions — do implementation details leak across module boundaries?
- Interface boundaries — are modules talking through clean interfaces or reaching into each other's internals?
- Shared mutable state — are there globals, singletons, or shared state that creates invisible coupling?

Read import statements, dependency files, and sample code. Name the files and
the dependency chains; "high coupling" without evidence is worthless.

## scalability

Evaluate:
- Bottlenecks — are there synchronous operations, single-threaded processing, or blocking calls that will choke under load?
- Single points of failure — what breaks if one component goes down?
- Data patterns — N+1 queries, unbounded collection loading, missing pagination?
- Resource management — connection pools, file handles, memory allocation, cleanup
- Caching strategy — is there one? Is it correct? Is cache invalidation handled?
- Concurrency model — how does the system handle multiple simultaneous users/requests?

Read database queries, API handlers, configuration files, and infrastructure
code. "Won't scale" without pointing at code is hand-waving.

## libraries

Evaluate:
- Redundancy — are there multiple libraries doing the same thing? (e.g., three HTTP clients, two ORMs)
- Currency — are dependencies reasonably up to date, or are there known-vulnerable versions?
- Weight — are there heavy dependencies pulled in for trivial functionality?
- Abandonment — are any dependencies unmaintained, archived, or showing no recent activity?
- Security posture — are there known CVEs in the dependency tree? Check lock files if present.
- Standard library usage — is the project pulling in libraries for things the language already provides?

Read package manifests, lock files, and import statements. Name the library
and the problem; "too many dependencies" is not a finding.

## conventions

Evaluate:
- Naming consistency — are files, functions, variables, and classes named using consistent conventions?
- Pattern adherence — does the codebase follow its own patterns, or does every file do things differently?
- Error handling patterns — is error handling consistent, or does each function invent its own approach?
- Configuration patterns — is config handled one way, or scattered across env vars, files, and hardcoded values?
- Code style — is there a linter/formatter configured? Is it enforced? Are there violations?
- Documentation patterns — are some files documented and others bare? Is the documentation style consistent?

Sample files across different directories and compare. Show both sides of an
inconsistency: "auth.js:12 uses callbacks, api.js:34 uses async/await — pick one."

## Discipline

About 15 high-confidence findings beat 50 speculative ones. Deduplicate across
aspects before returning. If an aspect is genuinely healthy, return one
sentence saying so, for the survey's Strengths, instead of manufactured findings.
