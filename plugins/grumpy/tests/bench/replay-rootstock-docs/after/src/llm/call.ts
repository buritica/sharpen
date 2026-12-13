import { LlmDeadlineError, LlmHttpError, LlmResponseError, LlmTransportError } from "./errors.ts";

/**
 * What one failed attempt was, read off whatever was thrown: this module's
 * own errors, or an injected client's (a gaxios-style error carrying a
 * `status`, `response.status` or a numeric `code`).
 */
export type Failure =
  | { readonly kind: "status"; readonly status: number; readonly retryAfterMs: number | undefined }
  | { readonly kind: "transport"; readonly timeout: boolean }
  | { readonly kind: "response"; readonly reason: "unreadable" | "missing" }
  | { readonly kind: "deadline" }
  | { readonly kind: "other" };

/**
 * The HTTP status behind a thrown error, wherever a client put it: `status`,
 * `response.status`, or `code` (older clients put it there, sometimes as a
 * string). Only 100-599 counts, so a DOMException's legacy numeric `code`
 * (a timeout is 23) is not read as a status.
 */
export function httpStatusOf(err: unknown): number | undefined {
  if (typeof err !== "object" || err === null) return undefined;
  const { status, code, response } = err as {
    status?: unknown;
    code?: unknown;
    response?: { status?: unknown };
  };
  for (const value of [status, response?.status, code]) {
    if (typeof value === "number" && Number.isInteger(value) && value >= 100 && value <= 599) {
      return value;
    }
    if (typeof value === "string" && /^\d{3}$/.test(value)) return Number(value);
  }
  return undefined;
}

/** True for a timed-out request in any of the shapes clients use: name or code `TimeoutError`, `AbortError`, or `ECONNABORTED`. */
export function isTimeoutLike(err: unknown): boolean {
  if (typeof err !== "object" || err === null) return false;
  const { code, name } = err as { code?: unknown; name?: unknown };
  return (
    code === "TimeoutError" ||
    code === "ECONNABORTED" ||
    name === "TimeoutError" ||
    name === "AbortError"
  );
}

function headerOf(headers: unknown, name: string): string | null {
  if (headers instanceof Headers) return headers.get(name);
  if (typeof headers === "object" && headers !== null) {
    const value = (headers as Record<string, unknown>)[name];
    return typeof value === "string" ? value : null;
  }
  return null;
}

export function classifyFailure(err: unknown): Failure {
  if (err instanceof LlmDeadlineError) return { kind: "deadline" };
  if (err instanceof LlmHttpError) {
    return { kind: "status", status: err.status, retryAfterMs: err.retryAfterMs };
  }
  if (err instanceof LlmTransportError) return { kind: "transport", timeout: err.timeout };
  if (err instanceof LlmResponseError) return { kind: "response", reason: err.reason };
  if (isTimeoutLike(err)) return { kind: "transport", timeout: true };
  const status = httpStatusOf(err);
  if (status !== undefined) {
    const raw = headerOf(
      (err as { response?: { headers?: unknown } }).response?.headers,
      "retry-after",
    );
    const seconds =
      raw !== null && /^\d+$/.test(raw.trim()) ? Number(raw.trim()) * 1000 : undefined;
    return { kind: "status", status, retryAfterMs: seconds };
  }
  const code = typeof err === "object" && err !== null ? Reflect.get(err, "code") : undefined;
  if (typeof code === "string") return { kind: "transport", timeout: false };
  return { kind: "other" };
}

/**
 * How a call retries, as data. Every value is the caller's: rootstock picks
 * none of them, because the apps that share this client retry differently on
 * purpose and moving one onto another's numbers is a measured change.
 */
export interface RetryPolicy {
  /** Extra attempts after the first. 0 fails on the first failure. */
  readonly maxRetries: number;
  /** The wait before the next attempt, given the 1-based number of the attempt that just failed. */
  readonly backoffMs: (failedAttempt: number) => number;
  /** Whether this failure is worth another attempt. A deadline is never retried, whatever this says. */
  readonly retryable: (failure: Failure) => boolean;
  /**
   * When set, a status failure's `Retry-After` is honored: the wait is the
   * larger of it and the backoff, and a `Retry-After` above this cap fails
   * the call at once instead of sleeping on it. Unset, `Retry-After` is ignored.
   */
  readonly retryAfterCapMs?: number | undefined;
}

export interface RetryInfo {
  readonly attempt: number;
  readonly maxRetries: number;
  readonly delayMs: number;
  readonly failure: Failure;
  readonly error: unknown;
}

export interface RunOptions {
  readonly method: string;
  readonly policy: RetryPolicy;
  /** Overrides `policy.maxRetries` for this call. */
  readonly maxRetries?: number | undefined;
  /**
   * Wall-clock budget for the whole call: every attempt, every backoff and
   * every body read. A retry whose wait would cross it is not attempted (the
   * failure that prompted it is the truer reason); a deadline that fires
   * mid-request aborts it and the call fails with `LlmDeadlineError`.
   */
  readonly deadlineMs?: number | undefined;
  readonly sleep?: ((ms: number) => Promise<void>) | undefined;
  /** Monotonic milliseconds; defaults to `performance.now`. */
  readonly now?: (() => number) | undefined;
  /**
   * Called before each wait, never on the attempt that gives up. Not caught:
   * a hook that throws rejects `runAttempts` with its own error.
   */
  readonly onRetry?: ((info: RetryInfo) => void) | undefined;
}

export type Attempted<T> =
  | { readonly ok: true; readonly value: T; readonly attempts: number; readonly latencyMs: number }
  | {
      readonly ok: false;
      readonly error: unknown;
      readonly failure: Failure;
      readonly attempts: number;
    };

/**
 * Runs `attempt` until it resolves, the policy says stop, or the deadline
 * passes. Never throws for a failed call: the last error comes back as
 * `{ ok: false }` with the number of attempts made, so a caller that
 * accounts per request (or per text) can count them. It rejects only when
 * `onRetry` throws.
 */
export async function runAttempts<T>(
  options: RunOptions,
  attempt: (signal: AbortSignal | undefined) => Promise<T>,
): Promise<Attempted<T>> {
  const { policy, deadlineMs } = options;
  const maxRetries = options.maxRetries ?? policy.maxRetries;
  const sleep = options.sleep ?? ((ms: number) => Bun.sleep(ms));
  const now = options.now ?? (() => performance.now());
  const started = now();
  const deadline = deadlineMs === undefined ? undefined : AbortSignal.timeout(deadlineMs);
  const fitsDeadline = (delay: number): boolean =>
    deadlineMs === undefined || now() - started + delay < deadlineMs;

  for (let n = 1; ; n++) {
    try {
      const value = await attempt(deadline);
      return { ok: true, value, attempts: n, latencyMs: now() - started };
    } catch (thrown) {
      const error =
        deadline?.aborted && deadlineMs !== undefined
          ? new LlmDeadlineError(options.method, deadlineMs)
          : thrown;
      const failure = classifyFailure(error);
      const fail = { ok: false as const, error, failure, attempts: n };
      // `!(n <= maxRetries)`, not `n > maxRetries`: a NaN maxRetries stops instead of retrying forever.
      if (failure.kind === "deadline" || !(n <= maxRetries) || !policy.retryable(failure)) {
        return fail;
      }
      let delayMs = policy.backoffMs(n);
      if (policy.retryAfterCapMs !== undefined && failure.kind === "status") {
        const asked = failure.retryAfterMs;
        if (asked !== undefined && asked > policy.retryAfterCapMs) return fail;
        delayMs = Math.max(delayMs, asked ?? 0);
      }
      if (!fitsDeadline(delayMs)) return fail;
      options.onRetry?.({ attempt: n, maxRetries, delayMs, failure, error });
      await sleep(delayMs);
    }
  }
}
