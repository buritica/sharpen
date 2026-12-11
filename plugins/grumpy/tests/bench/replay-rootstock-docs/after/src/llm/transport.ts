import { LlmConfigError, LlmHttpError, LlmResponseError, LlmTransportError } from "./errors.ts";

/** The two model methods this module speaks. Both are served on both surfaces. */
export type ModelMethod = "generateContent" | "embedContent";

/** One request, as the client hands it to a transport. */
export interface TransportRequest {
  readonly model: string;
  readonly method: ModelMethod;
  readonly body: unknown;
  /** This attempt's own time budget. */
  readonly timeoutMs: number;
  /** The whole call's deadline, when it has one. The transport aborts on it too. */
  readonly signal?: AbortSignal | undefined;
}

/**
 * Where a request goes and how it carries its credential. A transport sends
 * ONE attempt: retries, deadlines and usage belong to the client.
 *
 * `send` resolves the parsed JSON body of a 2xx answer. What it rejects with
 * depends on the transport: `apiKeyTransport` raises this module's errors;
 * `vertexTransport` lets the injected client's own errors through untouched,
 * because the caller owns that client and already reads its error shapes.
 * `classifyFailure` reads both.
 */
export interface LlmTransport {
  readonly surface: "api-key" | "vertex";
  /** The URL a request for this model and method goes to. Never carries a credential. */
  url(model: string, method: ModelMethod): string;
  send(request: TransportRequest): Promise<unknown>;
  /** Removes every credential this transport holds from `text`. */
  scrub(text: string): string;
}

/** Google's API-key surface. */
export const API_KEY_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models";

/** A header value is printable ASCII with no whitespace; a runtime refuses anything else and its message repeats the value. */
const INVALID_HEADER_CHARS = /[^\x21-\x7e]/;

export interface ApiKeyTransportOptions {
  readonly apiKey: string;
  /** Defaults to the global `fetch`, read at call time so a test can swap it. */
  readonly fetch?: typeof fetch | undefined;
  /** Defaults to `API_KEY_BASE_URL`. */
  readonly baseUrl?: string | undefined;
  /** What a scrubbed credential reads as. Defaults to `<redacted>`. */
  readonly redaction?: string | undefined;
}

/**
 * The `Retry-After` header in milliseconds: delta-seconds or an HTTP date
 * (RFC 9110). Undefined when absent or unreadable; a date in the past reads 0.
 */
export function parseRetryAfter(
  header: string | null,
  now: number = Date.now(),
): number | undefined {
  if (header === null) return undefined;
  const trimmed = header.trim();
  if (/^\d+$/.test(trimmed)) return Number(trimmed) * 1000;
  const at = Date.parse(trimmed);
  return Number.isFinite(at) ? Math.max(0, at - now) : undefined;
}

/** Replaces every occurrence of each secret (and its trimmed form) in `text`. */
export function scrubSecrets(text: string, secrets: readonly string[], redaction: string): string {
  let out = text;
  for (const secret of secrets) {
    for (const s of new Set([secret, secret.trim()])) {
      if (s) out = out.split(s).join(redaction);
    }
  }
  return out;
}

/**
 * The API-key surface. The key rides the `x-goog-api-key` header, never the
 * URL: a runtime copies a failed request's URL onto its error, and a crash
 * handler logs that error whole.
 *
 * The key is trimmed before it is sent. A key a header cannot carry is
 * refused at send time with `LlmConfigError`, whose message never repeats it.
 * A non-2xx answer rejects with `LlmHttpError`; a request that got no answer
 * with `LlmTransportError`; a body that cannot be read with
 * `LlmResponseError`. Every message passes through `scrub` first.
 */
export function apiKeyTransport(options: ApiKeyTransportOptions): LlmTransport {
  const raw = options.apiKey;
  const key = raw.trim();
  const baseUrl = options.baseUrl ?? API_KEY_BASE_URL;
  const redaction = options.redaction ?? "<redacted>";
  const scrub = (text: string): string => scrubSecrets(text, [raw], redaction);
  const url = (model: string, method: ModelMethod): string => `${baseUrl}/${model}:${method}`;

  const readText = async (res: Response, method: ModelMethod): Promise<string> => {
    try {
      return await res.text();
    } catch (err) {
      if (isAbort(err)) throw transportError(err, method, scrub);
      throw new LlmResponseError(
        `${method}: response unreadable: ${scrub(messageOf(err))}`,
        "unreadable",
        "",
      );
    }
  };

  return {
    surface: "api-key",
    url,
    scrub,
    async send(request) {
      if (INVALID_HEADER_CHARS.test(key)) {
        throw new LlmConfigError("the API key contains characters a request header cannot carry");
      }
      const perAttempt = AbortSignal.timeout(request.timeoutMs);
      const signal = request.signal ? AbortSignal.any([perAttempt, request.signal]) : perAttempt;
      const doFetch = options.fetch ?? globalThis.fetch;
      // Serialized outside the try: a body that cannot serialize is the caller's bug, not a transport failure to retry.
      const body = JSON.stringify(request.body);
      let res: Response;
      try {
        res = await doFetch(url(request.model, request.method), {
          method: "POST",
          headers: { "content-type": "application/json", "x-goog-api-key": key },
          body,
          signal,
        });
      } catch (err) {
        throw transportError(err, request.method, scrub);
      }
      const text = await readText(res, request.method);
      if (!res.ok) {
        throw new LlmHttpError(
          request.method,
          res.status,
          scrub(text),
          parseRetryAfter(res.headers.get("retry-after")),
        );
      }
      try {
        return JSON.parse(text) as unknown;
      } catch {
        throw new LlmResponseError(
          `${request.method}: response is not JSON`,
          "unreadable",
          scrub(text).slice(0, 500),
        );
      }
    },
  };
}

/** The one method a Vertex transport needs from an authenticated client. `google-auth-library`'s clients satisfy it structurally. */
export interface VertexRequestClient {
  request<T>(opts: {
    url: string;
    method: "POST";
    timeout: number;
    data: unknown;
    signal?: AbortSignal;
  }): Promise<{ data: T }>;
}

export interface VertexTransportOptions {
  readonly project: string;
  /** Defaults to `global`, the only location some models are served from. */
  readonly location?: string | undefined;
  /** An authenticated client, or a function that resolves one (lazy credentials). */
  readonly client: VertexRequestClient | (() => Promise<VertexRequestClient>);
}

/** The Vertex host for a location: `aiplatform.googleapis.com` for `global`, the regional host otherwise. */
export function vertexHost(location: string): string {
  return location === "global"
    ? "https://aiplatform.googleapis.com"
    : `https://${location}-aiplatform.googleapis.com`;
}

export interface ClientTransportOptions {
  /** Where a request for a model and method goes. */
  readonly url: (model: string, method: ModelMethod) => string;
  /** An authenticated client, or a function that resolves one (lazy credentials). */
  readonly client: VertexRequestClient | (() => Promise<VertexRequestClient>);
  readonly surface?: LlmTransport["surface"] | undefined;
}

/**
 * Any surface, through a request client the caller owns: the caller builds
 * the URL and authenticates (service account, impersonation, an API key in
 * its own header). The client's own errors pass through untouched. The
 * transport holds no secret, so `scrub` is the identity.
 */
export function clientTransport(options: ClientTransportOptions): LlmTransport {
  // ponytail: the resolver runs per attempt; memoize it when a caller passes one that builds a fresh auth client
  const resolve = async (): Promise<VertexRequestClient> =>
    typeof options.client === "function" ? options.client() : options.client;
  return {
    surface: options.surface ?? "vertex",
    url: options.url,
    scrub: (text) => text,
    async send(request) {
      const client = await resolve();
      const { data } = await client.request<unknown>({
        url: options.url(request.model, request.method),
        method: "POST",
        timeout: request.timeoutMs,
        data: request.body,
        ...(request.signal ? { signal: request.signal } : {}),
      });
      return data;
    },
  };
}

/**
 * The Vertex surface, through a client the caller authenticates (service
 * account, impersonation, workload identity: the caller's choice, so this
 * module never loads an auth library). The client's own errors pass through
 * untouched.
 */
export function vertexTransport(options: VertexTransportOptions): LlmTransport {
  const location = options.location ?? "global";
  return clientTransport({
    surface: "vertex",
    client: options.client,
    url: (model, method) =>
      `${vertexHost(location)}/v1/projects/${options.project}/locations/${location}/publishers/google/models/${model}:${method}`,
  });
}

function messageOf(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function isAbort(err: unknown): boolean {
  const name = err instanceof Error ? err.name : "";
  return name === "TimeoutError" || name === "AbortError";
}

function transportError(
  err: unknown,
  method: ModelMethod,
  scrub: (text: string) => string,
): LlmTransportError {
  const kind = err instanceof Error ? err.name : undefined;
  const rawCode = err instanceof Error ? Reflect.get(err, "code") : undefined;
  const code = typeof rawCode === "string" ? rawCode : undefined;
  const label = [kind, code].filter(Boolean).join(" ");
  const detail = scrub(messageOf(err));
  return new LlmTransportError(
    `${method} request failed${label ? ` (${label})` : ""}: ${detail}`,
    detail,
    kind,
    code,
  );
}
