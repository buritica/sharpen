import { type Attempted, type RetryInfo, type RetryPolicy, runAttempts } from "./call.ts";
import { LlmResponseError } from "./errors.ts";
import type { LlmTransport, ModelMethod } from "./transport.ts";

/** The token counts a response reported, each undefined when absent or not a finite number. */
export interface TokenCounts {
  readonly prompt: number | undefined;
  readonly candidates: number | undefined;
  readonly thoughts: number | undefined;
  readonly total: number | undefined;
}

/**
 * One successful call's usage, handed to `onUsage` once per call (never per
 * attempt: a failed attempt returns nothing to read).
 *
 * `inputTokens` is the prompt; `outputTokens` is candidates plus thinking
 * (thinking bills at the output rate). A missing count reads 0 there, and
 * `reported` says whether the response carried usage at all, so a caller
 * that must not record a silent zero can skip it.
 */
export interface LlmUsage {
  readonly model: string;
  readonly method: ModelMethod;
  readonly purpose: string | undefined;
  readonly inputTokens: number;
  readonly outputTokens: number;
  readonly counts: TokenCounts;
  readonly reported: boolean;
  readonly attempts: number;
  readonly latencyMs: number;
}

function finite(v: unknown): number | undefined {
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
}

/** Reads `usageMetadata` (or `usage_metadata`) off a response, in either key spelling. */
export function readTokenCounts(response: unknown): { counts: TokenCounts; reported: boolean } {
  const r = (typeof response === "object" && response !== null ? response : {}) as Record<
    string,
    unknown
  >;
  const meta = (r.usageMetadata ?? r.usage_metadata) as Record<string, unknown> | undefined;
  const m = typeof meta === "object" && meta !== null ? meta : {};
  return {
    counts: {
      prompt: finite(m.promptTokenCount ?? m.prompt_token_count),
      candidates: finite(m.candidatesTokenCount ?? m.candidates_token_count),
      thoughts: finite(m.thoughtsTokenCount ?? m.thoughts_token_count),
      total: finite(m.totalTokenCount ?? m.total_token_count),
    },
    reported: meta !== undefined && meta !== null,
  };
}

export interface GenerateRequest {
  readonly model: string;
  /** A prompt string (sent as one text part), or the `contents` array as the API takes it. */
  readonly contents: string | readonly unknown[];
  readonly systemInstruction?: string | undefined;
  /** Sent as given; omitted when undefined. */
  readonly generationConfig?: Readonly<Record<string, unknown>> | undefined;
  /**
   * When true (the default), a response with no text in its first
   * candidate's first part fails the attempt with `LlmResponseError`
   * (`missing`), which the retry policy may retry. When false, it succeeds
   * with `text` undefined and is metered, and the caller decides. A
   * `MAX_TOKENS` answer with no text is deterministic: a policy that
   * retries `missing` pays for it again on every attempt.
   */
  readonly requireText?: boolean | undefined;
}

export interface GenerateResult {
  /** The first candidate's first part's text, when it is a string. */
  readonly text: string | undefined;
  readonly finishReason: string | undefined;
  readonly response: unknown;
  readonly usage: LlmUsage;
}

export interface EmbedRequest {
  readonly model: string;
  readonly text: string;
  readonly outputDimensionality?: number | undefined;
  readonly taskType?: string | undefined;
  readonly title?: string | undefined;
  /** Adds `model: "models/<model>"` to the body, which the API-key surface accepts and some callers send. */
  readonly modelField?: boolean | undefined;
  /** As `GenerateRequest.requireText`, for `embedding.values`. Default true. */
  readonly requireValues?: boolean | undefined;
}

export interface EmbedResult {
  readonly values: number[] | undefined;
  /** The top-level flag Vertex sets when it shortened the input. The API-key surface never sets it. */
  readonly truncated: boolean;
  readonly response: unknown;
  readonly usage: LlmUsage;
}

/** Per-call overrides. */
export interface CallOptions {
  /** A label passed through to `onUsage`: what the call was for. */
  readonly purpose?: string | undefined;
  readonly deadlineMs?: number | undefined;
  readonly maxRetries?: number | undefined;
  readonly timeoutMs?: number | undefined;
  /** Replaces the client's `onRetry` for this call (a caller that logs what it was sending). */
  readonly onRetry?:
    | ((info: RetryInfo & { readonly model: string; readonly method: ModelMethod }) => void)
    | undefined;
}

export interface GeminiClientOptions {
  readonly transport: LlmTransport;
  readonly retry: RetryPolicy;
  /** Per-attempt time budget; one number for both methods or one per method. */
  readonly timeoutMs: number | { readonly generate: number; readonly embed: number };
  /**
   * Once per successful call. Not caught: a hook that throws fails the call it was metering.
   * An attempt that fails `requireText`/`requireValues` was billed but is not metered here:
   * its `LlmResponseError.body` holds the first 500 characters of the scrubbed response,
   * usually including `usageMetadata` when no text came back.
   */
  readonly onUsage?: ((usage: LlmUsage) => void) | undefined;
  /** Before each retry's wait. Not caught: a hook that throws fails the call. */
  readonly onRetry?:
    | ((info: RetryInfo & { readonly model: string; readonly method: ModelMethod }) => void)
    | undefined;
  readonly sleep?: ((ms: number) => Promise<void>) | undefined;
  readonly now?: (() => number) | undefined;
}

export interface GeminiClient {
  readonly transport: LlmTransport;
  /** Resolves the result, or rejects with the last attempt's error. */
  generate(request: GenerateRequest, options?: CallOptions): Promise<GenerateResult>;
  embed(request: EmbedRequest, options?: CallOptions): Promise<EmbedResult>;
  /**
   * As `generate`, but a failed call resolves `{ ok: false }` with its
   * attempt count. A throwing `onUsage` or `onRetry` hook still rejects.
   */
  tryGenerate(request: GenerateRequest, options?: CallOptions): Promise<Attempted<GenerateResult>>;
  tryEmbed(request: EmbedRequest, options?: CallOptions): Promise<Attempted<EmbedResult>>;
}

/** The `generateContent` body for a request. Exported so a golden can pin it without a network. */
export function generateBody(request: GenerateRequest): Record<string, unknown> {
  const body: Record<string, unknown> = {
    contents:
      typeof request.contents === "string"
        ? [{ parts: [{ text: request.contents }] }]
        : request.contents,
  };
  if (request.generationConfig !== undefined) body.generationConfig = request.generationConfig;
  if (request.systemInstruction) {
    body.systemInstruction = { parts: [{ text: request.systemInstruction }] };
  }
  return body;
}

/** The `embedContent` body for a request. */
export function embedBody(request: EmbedRequest): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (request.modelField) body.model = `models/${request.model}`;
  body.content = { parts: [{ text: request.text }] };
  if (request.taskType !== undefined) body.taskType = request.taskType;
  if (request.title !== undefined) body.title = request.title;
  if (request.outputDimensionality !== undefined) {
    body.outputDimensionality = request.outputDimensionality;
  }
  return body;
}

function firstCandidate(response: unknown): Record<string, unknown> | undefined {
  const candidates = (response as { candidates?: unknown } | null)?.candidates;
  const first = Array.isArray(candidates) ? candidates[0] : undefined;
  return typeof first === "object" && first !== null
    ? (first as Record<string, unknown>)
    : undefined;
}

// ponytail: reads parts[0] only; skip `thought: true` parts when a caller sets includeThoughts
function firstText(response: unknown): string | undefined {
  const parts = (firstCandidate(response)?.content as { parts?: unknown } | undefined)?.parts;
  const text = Array.isArray(parts)
    ? (parts[0] as { text?: unknown } | undefined)?.text
    : undefined;
  return typeof text === "string" ? text : undefined;
}

function embeddingValues(response: unknown): number[] | undefined {
  const values = (response as { embedding?: { values?: unknown } } | null)?.embedding?.values;
  return Array.isArray(values) ? (values as number[]) : undefined;
}

/**
 * The Gemini client: generate and embed over one transport, one retry
 * policy and one usage hook. It parses nothing the caller asked to keep raw:
 * JSON in a text answer, fences, task-specific checks stay with the caller.
 */
export function geminiClient(options: GeminiClientOptions): GeminiClient {
  const { transport } = options;
  const timeoutFor = (method: ModelMethod): number =>
    typeof options.timeoutMs === "number"
      ? options.timeoutMs
      : method === "generateContent"
        ? options.timeoutMs.generate
        : options.timeoutMs.embed;

  const missing = (method: ModelMethod, what: string, response: unknown): LlmResponseError =>
    new LlmResponseError(
      `${method}: response carried no ${what}`,
      "missing",
      transport.scrub(JSON.stringify(response) ?? "").slice(0, 500),
    );

  async function run<T>(
    method: ModelMethod,
    model: string,
    body: unknown,
    call: CallOptions,
    check: (response: unknown) => void,
    finish: (response: unknown, usage: LlmUsage) => T,
  ): Promise<Attempted<T>> {
    const attempted = await runAttempts(
      {
        method,
        policy: options.retry,
        maxRetries: call.maxRetries,
        deadlineMs: call.deadlineMs,
        sleep: options.sleep,
        now: options.now,
        onRetry: (info) => (call.onRetry ?? options.onRetry)?.({ ...info, model, method }),
      },
      async (signal) => {
        const response = await transport.send({
          model,
          method,
          body,
          timeoutMs: call.timeoutMs ?? timeoutFor(method),
          signal,
        });
        check(response);
        return response;
      },
    );
    if (!attempted.ok) return attempted;
    const { counts, reported } = readTokenCounts(attempted.value);
    const usage: LlmUsage = {
      model,
      method,
      purpose: call.purpose,
      inputTokens: counts.prompt ?? 0,
      outputTokens: (counts.candidates ?? 0) + (counts.thoughts ?? 0),
      counts,
      reported,
      attempts: attempted.attempts,
      latencyMs: attempted.latencyMs,
    };
    options.onUsage?.(usage);
    return { ...attempted, value: finish(attempted.value, usage) };
  }

  const tryGenerate = (request: GenerateRequest, call: CallOptions = {}) =>
    run(
      "generateContent",
      request.model,
      generateBody(request),
      call,
      (response) => {
        if (request.requireText !== false && firstText(response) === undefined) {
          throw missing("generateContent", "text", response);
        }
      },
      (response, usage): GenerateResult => {
        const reason = firstCandidate(response)?.finishReason;
        return {
          text: firstText(response),
          finishReason: typeof reason === "string" ? reason : undefined,
          response,
          usage,
        };
      },
    );

  const tryEmbed = (request: EmbedRequest, call: CallOptions = {}) =>
    run(
      "embedContent",
      request.model,
      embedBody(request),
      call,
      (response) => {
        if (request.requireValues !== false && embeddingValues(response) === undefined) {
          throw missing("embedContent", "embedding values", response);
        }
      },
      (response, usage): EmbedResult => ({
        values: embeddingValues(response),
        truncated: (response as { truncated?: unknown } | null)?.truncated === true,
        response,
        usage,
      }),
    );

  const settle = async <T>(attempted: Promise<Attempted<T>>): Promise<T> => {
    const done = await attempted;
    if (done.ok) return done.value;
    throw done.error;
  };

  return {
    transport,
    tryGenerate,
    tryEmbed,
    generate: (request, call) => settle(tryGenerate(request, call)),
    embed: (request, call) => settle(tryEmbed(request, call)),
  };
}
