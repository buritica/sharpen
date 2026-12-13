# rootstock

Shared capabilities for Bun + Postgres knowledge systems: source adapters,
ingestion, chunking, embeddings, retrieval and versioned judgments. Several
systems graft onto one tested root.

Plain TypeScript with no build step. Bun runs the source directly.

## Install

Pin an exact version from npm:

```sh
bun add --exact @buritica/rootstock
```

The office-document extractor needs its optional peers (`jszip`, `mammoth`,
`unpdf`); nothing else pulls them in. `serve` needs the MCP SDK server
(`@modelcontextprotocol/server >=2.4.0 <3`) and `zod ^4.5.4`; `serve/auth`
also needs `better-auth`, `@better-auth/mcp` and `@better-auth/cimd`, each
`>=1.7.17 <1.8`. All are optional peers, so the app's own copies are the ones
that load; `serve` itself never loads Better Auth. An optional peer that is
installed must still satisfy its range, even in an app that never imports
`serve`: a `better-auth` below 1.7.17 makes the package manager warn. `@better-auth/mcp` depends
on `@better-auth/oauth-provider ^1.7.17`, so that package and
`@better-auth/core` float with each lockfile: pin them in yours and name the
resolved versions when you bump.

Each capability is a subpath export:

```ts
import { runGoldenCli, type GoldenSuite } from "@buritica/rootstock/golden";
```

## Capabilities

| Subpath | Status | What it does |
|---|---|---|
| `golden` | v0.0.1 | Golden snapshots that prove a refactor or extraction changed nothing: canonical JSON, capture/check, a recording `fetch`, seeded vectors and throwaway Postgres |
| `golden/bun-test` | v0.0.1 | Registers golden suites as `bun test` cases |
| `embed` | v0.19.0 | Embedding bookkeeping: an `embed` config slice per vector table, `stalePredicate` (the one SQL text for which vectors are stale and why), a read-only `census` by reason, guarded writes (`guardedReplaceSet`, `guardedUpsertRow`) that stamp exactly what was embedded and refuse a write whose source moved, run-start guards on the vector column and hash function, and a rewrite ceiling. `embed/conformance` is a DB-backed case kit an app runs against its own tables |
| `graph` | v0.18.0 | The target graph layer (`docs/target.md`): the vocabulary, the schema template, chunks and reads, and the write unit (`writeUnit`): every graph write checked against the vocabulary, taken under one sorted set of transaction advisory locks with a bounded wait, compared before it is written, and audited with its undo payload when the audit sink is on. Edge rules, app extensions and a reverse body patch are options |
| `retrieval` | v0.9.0 | Hybrid search pieces: `bm25Query` builds a top-K BM25 statement for a `lakebase_bm25` index (the `lakebase_text` Postgres extension), with an optional candidate `budget` (a `set local` run first, since the index caps candidates before SQL `limit`), and `reciprocalRankFusion` merges ranked lists whose scores are not comparable. The database needs the extension and a `lakebase_bm25` index built after the table is populated |
| `runner` | v0.17.0 | The pull runner (`runPull`: fetch outside the transaction, a batch transaction per batch with its cursor, quarantine, a quota breaker, a run record, a `beforeSettle` hook for work that needs the whole listing), plan mode (`planPull`) and the queue drain (`drainQueue`) |
| `source` | v0.18.0 | Sources on the target (`docs/target.md` §4): a connector and mapping on `runPull`, a push door, and listing reconciliation that archives behind a brake |
| `source/notion` | v0.17.2 | The Notion connector on the source contract (`docs/target.md` §4): `createNotionClient` (every call a read, paced by your bucket, 429s waited and 5xx retried through `retry`'s envelope; the HTTP call, clock and timeout signal injected), a depth-first block walk that labels Notion AI meeting notes and keeps going past refused or unshared subtrees, `bodyOf`/`bodyWithAnchors` (headings as Markdown lines with their offsets; `markup: "markdown"` adds list, to-do, code, quote and divider markup), visible omission markers by default (`omissions: "silent"` drops them), the property normalizer and readers (`titleOf`, `sourceStatusOf`, `dateOf`, `aiSummaryOf`, `propertiesBody`), and `notionConnector`: one data source listed by last edit from a watermark (`>=`, early stop, oldest first) with records hashed by `contentHashOf` |
| `serve` | v0.17.1 | An MCP server behind one `handle(req)`: `createMcpService` runs auth, Host/Origin checks, body limits, the refusal and serving buckets and a deadline in front of the SDK's entry, with every response byte that differs between servers named in a profile; one `registerTool` seam checks scopes, charges the per-tool buckets, concurrency groups and turn budget, and records every call; `installSeams` does the same for a stdio server; liveness, cached readiness probes and a draining shutdown; `serveSlice` for config |
| `serve/auth` | v0.17.0 | `defineAuth`: one Better Auth instance as an MCP OAuth resource server (JWT, the MCP and CIMD plugins, magic link or Google sign-in, listed redirects, its rate limiter always on), the routes `serve` mounts, `verify` for the MCP path and `assertStoreReady` for startup |
| `tools` | v0.18.0 | The default MCP tool pack and its one result envelope (`docs/target.md` §7), with five levels an app extends it at |
| `usage` | v0.17.0 | What a tool call cost and who made it: `postgresCallLog` batches call records into a table you name (rootstock's migration creates `rootstock.mcp_calls`) without ever delaying a call and prunes it to the slice's `callLog.retention` (0.14.0), `prometheusToolMetrics` counts handler calls, `createSpendCeiling` keeps a daily per-caller total (tokens or dollars) and refuses past it, `usageWiring` binds pricing (the `runs` price table) and error classes into `serve`; `usageSlice` for config |

More arrive in phases. Phase 1 extractions must be byte-identical: each
consumer adopts a module only where its goldens stay unchanged. Changes that
can alter answers come later, one measured change at a time.


## Model calls

`@buritica/rootstock/llm` sends Gemini `generateContent` and `embedContent`
requests. It picks no policy: the model, the request fields, the timeouts,
the retry policy and what to do with usage are all the caller's, because the
apps that share it retry differently on purpose.

- **Pick a transport.** `apiKeyTransport({ apiKey })` sends the key in the
  `x-goog-api-key` header, never the URL, and scrubs it (and its trimmed
  form) from every error it builds. Its errors are `LlmHttpError` (status,
  scrubbed body, `Retry-After`), `LlmTransportError` (no answer; `timeout`,
  `code`, no `cause`) and `LlmResponseError` (a body it could not read).
  `vertexTransport({ project, client })` and `clientTransport({ url, client })`
  post through a request client you authenticate (a `google-auth-library`
  client fits), and its errors pass through untouched.
- **Describe the retries.** A `RetryPolicy` is `maxRetries`, `backoffMs(n)`
  and `retryable(failure)`, where `classifyFailure` reads a failure as a
  status, a transport failure (timeout or not), a response without the
  expected part, or a deadline. Set `retryAfterCapMs` to honor `Retry-After`
  up to a cap. A per-call `deadlineMs` bounds the whole call, backoffs
  included. Concurrent calls back off independently, so jitter belongs in
  your `backoffMs`.
- **Read usage once.** `onUsage` gets one `LlmUsage` per successful call:
  input (prompt) and output (candidates plus thinking) tokens, the raw
  counts, whether the response reported usage at all, the attempts and the
  latency. A hook that throws fails the call it was metering. An attempt
  that fails `requireText`/`requireValues` was billed but is not metered;
  its `LlmResponseError.body` holds the first 500 characters of the
  scrubbed response, usually including the usage block.
- **Keep what is yours.** Parsing JSON out of a text answer, fences,
  truncation rules and error wording stay in the app. `requireText` and
  `requireValues` (default true) say whether a 2xx without the expected part
  fails the attempt, so a policy can retry it.

