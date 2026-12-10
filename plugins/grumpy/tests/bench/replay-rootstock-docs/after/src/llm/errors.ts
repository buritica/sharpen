/**
 * The errors `llm` throws. Each carries only text that passed through the
 * transport's scrub, never a request object: a runtime's own fetch error
 * holds the full request (Bun puts the URL on `err.path`), and an error that
 * reaches a log must not carry a credential out with it.
 */

/** A non-2xx answer. `body` is the scrubbed response text, whole; slice it where you print it. */
export class LlmHttpError extends Error {
  readonly status: number;
  readonly body: string;
  /** The server's `Retry-After`, in milliseconds, when it sent one this module could read. */
  readonly retryAfterMs: number | undefined;
  constructor(method: string, status: number, body: string, retryAfterMs: number | undefined) {
    super(`${method}: HTTP ${status}`);
    this.name = "LlmHttpError";
    this.status = status;
    this.body = body;
    this.retryAfterMs = retryAfterMs;
  }
}

/**
 * The request never got an answer: DNS, a reset, a refused connection, or a
 * per-attempt timeout. `message` is the runtime's message, scrubbed; `kind`
 * is the runtime's error name; `code` is its `code` when that is a string
 * (ECONNRESET, ConnectionRefused). There is no `cause`, on purpose.
 */
export class LlmTransportError extends Error {
  readonly kind: string | undefined;
  readonly code: string | undefined;
  /** The runtime's own message, scrubbed, without this module's prefix. */
  readonly detail: string;
  /** True when the attempt ran out of its own time (TimeoutError or AbortError). */
  readonly timeout: boolean;
  constructor(message: string, detail: string, kind: string | undefined, code: string | undefined) {
    super(message);
    this.name = "LlmTransportError";
    this.detail = detail;
    this.kind = kind;
    this.code = code;
    this.timeout = kind === "TimeoutError" || kind === "AbortError";
  }
}

/** The call ran past its whole-call deadline and was aborted. Names only the method and the budget. */
export class LlmDeadlineError extends Error {
  readonly method: string;
  readonly deadlineMs: number;
  constructor(method: string, deadlineMs: number) {
    super(`${method} exceeded its ${deadlineMs} ms deadline`);
    this.name = "LlmDeadlineError";
    this.method = method;
    this.deadlineMs = deadlineMs;
  }
}

/**
 * A 2xx answer without the part the caller needs: no candidate text, no
 * embedding values, or a body that is not JSON. `body` is the scrubbed
 * response text (empty when it could not be read).
 */
export class LlmResponseError extends Error {
  /** `unreadable`: the body could not be read or parsed. `missing`: it parsed, without the part the caller needs. */
  readonly reason: "unreadable" | "missing";
  readonly body: string;
  constructor(message: string, reason: "unreadable" | "missing", body: string) {
    super(message);
    this.name = "LlmResponseError";
    this.reason = reason;
    this.body = body;
  }
}

/** A client built with values it cannot send, such as an API key a header cannot carry. Never names the value. */
export class LlmConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "LlmConfigError";
  }
}
