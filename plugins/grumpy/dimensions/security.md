# Survey dimension: security

`/grumpy:survey` reads this file in Phase 2. It is not a command. The survey
gives you the persona for its `--level`, the path to explore (`[WT_PATH]`,
narrowed by `--scope`) and its Phase 1 repo map. Run each aspect below as its
own pass over that path, so findings from one aspect don't colour how you judge
the next, and return every finding in the survey's finding contract (what,
where, why, severity 🚨/⚠️/🤔, fact or judgment), tagged with its aspect. If the
survey asked for some aspects only, run those.

Start from the files that matter here: auth middleware, route handlers,
configuration, dependency manifests and lock files, `.env.example`,
`Dockerfile`, `docker-compose.yml`, and any security docs. A finding's "why" is
the concrete consequence: data dump, account takeover, remote code execution.
[fact] is "line 42 concatenates user input into a query"; [judgment] is "this
design invites abuse".

## auth

Evaluate:
- Auth flow correctness — login, logout, token refresh, password reset: are they all implemented and sound?
- Authorization checks — are they present on every protected route? Are they consistent or do some routes skip them?
- Session management — expiry, invalidation, fixation: are sessions handled correctly or left to hope?
- Privilege escalation — can a regular user reach admin functionality through direct requests?
- Token handling — storage, transmission, validation, rotation: are tokens treated as secrets or as URL parameters?
- Password storage — hashing algorithm, salt, rounds: is it bcrypt/argon2 with proper rounds, or MD5 with dreams?

## data

Evaluate:
- Hardcoded secrets — API keys, passwords, tokens, connection strings in source code or committed config files
- PII in logs — are sensitive fields (emails, passwords, tokens, SSNs) logged? Are they masked?
- Error message leaks — do error responses reveal stack traces, internal paths, database schemas, or other internals?
- Sensitive data in responses — are fields like passwords, tokens, internal IDs filtered from API responses?
- Encryption — data at rest, data in transit, TLS configuration: is it present or aspirational?
- .env / config files — are they gitignored? Are .env.example files sanitized or do they contain real values?

## injection

Evaluate:
- SQL/NoSQL injection — are queries parameterized or built with string concatenation? Check every database call.
- XSS — output encoding, CSP headers, template escaping: is user input rendered safely or pasted into HTML?
- Command injection — are there shell calls that incorporate user input? Are they sanitized?
- Path traversal — do file operations use user-controlled paths? Can someone read ../../etc/passwd?
- SSRF — are there server-side requests with user-controlled URLs? Can someone make your server call localhost?
- Deserialization — is untrusted data being deserialized? Are there pickle.loads, JSON.parse on unvalidated input, or YAML.load without safe mode?

Show the vulnerable path: which file, which function, which parameter goes from
user input to a dangerous sink without validation.

## dependencies

Evaluate:
- Known CVEs — check dependency manifests and lock files for known-vulnerable versions. Note any obviously outdated packages.
- Outdated packages — major version lag, packages that haven't been updated in years, unmaintained dependencies
- Supply chain risks — typosquatting indicators (misspelled package names), unusual package sources, unpinned versions
- Lockfile integrity — does a lockfile exist? Is it committed? If not, builds are non-reproducible and vulnerable to supply chain attacks.
- Dependency scope — are dev dependencies leaking into production builds? Are test utilities bundled in releases?
- Excessive permissions — do dependencies require unusual system access, postinstall scripts, or native compilation?

Name the dependency, the version and the problem. "Dependencies are outdated"
is a headline, not a finding.

## Discipline

About 15 high-confidence findings beat 50 speculative ones. Deduplicate across
aspects before returning. If an aspect is genuinely healthy, return one
sentence saying so, for the survey's Strengths, instead of manufactured findings.
