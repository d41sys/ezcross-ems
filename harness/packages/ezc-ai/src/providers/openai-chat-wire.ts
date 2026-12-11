/**
 * OpenAI Chat Completions wire shapes (request params + streamed chunks), SDK-free.
 *
 * Design adapted from oh-my-pi (omp) packages/ai providers/openai-chat-wire.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Only the
 * subset this adapter sends or reads is modelled; every response field is
 * optional because OpenAI-compatible servers (Ollama, vLLM, LM Studio) omit
 * or null fields the OpenAI contract guarantees.
 */

export type ChatTextPart = { type: "text"; text: string };

export type ChatImagePart = { type: "image_url"; image_url: { url: string; detail?: "auto" | "low" | "high" } };

export type ChatContentPart = ChatTextPart | ChatImagePart;

export type ChatToolCallParam = {
	id: string;
	type: "function";
	function: { name: string; arguments: string };
};

export type ChatMessageParam =
	| { role: "system" | "developer"; content: string }
	| { role: "user"; content: string | ChatContentPart[] }
	| { role: "assistant"; content: string | null; tool_calls?: ChatToolCallParam[] }
	| { role: "tool"; tool_call_id: string; content: string };

export type ChatToolParam = {
	type: "function";
	function: { name: string; description: string; parameters: Record<string, unknown>; strict?: boolean };
};

export type ReasoningEffort = "minimal" | "low" | "medium" | "high";

export type ChatCompletionCreateParamsStreaming = {
	model: string;
	messages: ChatMessageParam[];
	stream: true;
	stream_options: { include_usage: true };
	tools?: ChatToolParam[];
	temperature?: number;
	/** Hosted OpenAI rejects `max_tokens` on newer models; compatible servers still expect it. */
	max_tokens?: number;
	max_completion_tokens?: number;
	reasoning_effort?: ReasoningEffort;
	store?: false;
};

export type ChatCompletionUsage = {
	prompt_tokens?: number | null;
	completion_tokens?: number | null;
	total_tokens?: number | null;
	prompt_tokens_details?: { cached_tokens?: number | null } | null;
	completion_tokens_details?: { reasoning_tokens?: number | null } | null;
};

export type ChunkToolCallDelta = {
	index?: number;
	id?: string | null;
	type?: "function";
	function?: { name?: string | null; arguments?: string | null };
};

export type ChunkChoice = {
	index?: number;
	delta?: {
		role?: string;
		content?: string | null;
		/** llama.cpp / DeepSeek-style reasoning channel. */
		reasoning_content?: string | null;
		/** Ollama / OpenRouter-style reasoning channel. */
		reasoning?: string | null;
		tool_calls?: ChunkToolCallDelta[] | null;
	} | null;
	finish_reason?: string | null;
};

/** In-band error object some servers stream instead of failing the HTTP request. */
export type ChunkError = { message?: string; type?: string | null; code?: string | number | null };

export type ChatCompletionChunk = {
	id?: string;
	model?: string;
	choices?: ChunkChoice[];
	usage?: ChatCompletionUsage | null;
	error?: ChunkError;
};

const DANGEROUS_OBJECT_KEYS = new Set(["__proto__", "constructor", "prototype"]);
const MAX_SANITIZE_DEPTH = 64;

export type OpenAIWireParseResult<T = ChatCompletionChunk> =
	| { ok: true; value: T }
	| { ok: false; error: string };

export type OpenAISseDataResult =
	| { kind: "done" }
	| { kind: "chunk"; chunk: ChatCompletionChunk }
	| { kind: "invalid"; error: string };

export type OpenAIToolArgumentsResult =
	| { ok: true; value: Record<string, unknown> }
	| {
			ok: false;
			error: string;
			rawJson: string;
			sentinel: { __parseError: string; __rawJson: string };
	  };

function isPlainRecord(value: unknown): value is Record<string, unknown> {
	if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
	const proto = Object.getPrototypeOf(value);
	return proto === Object.prototype || proto === null;
}

function own(record: Record<string, unknown>, key: string): unknown {
	return Object.hasOwn(record, key) ? record[key] : undefined;
}

function sanitizeJsonValue(value: unknown, depth: number, seen: WeakSet<object>): unknown {
	if (value === null || typeof value !== "object") return value;
	if (depth <= 0) return undefined;
	if (seen.has(value)) return undefined;
	seen.add(value);
	try {
		if (Array.isArray(value)) {
			const out: unknown[] = [];
			for (let i = 0; i < value.length; i++) {
				out.push(sanitizeJsonValue(value[i], depth - 1, seen));
			}
			return out;
		}
		if (!isPlainRecord(value)) return undefined;
		const out: Record<string, unknown> = {};
		for (const key of Object.keys(value)) {
			if (DANGEROUS_OBJECT_KEYS.has(key)) continue;
			const sanitized = sanitizeJsonValue(value[key], depth - 1, seen);
			if (sanitized !== undefined) {
				out[key] = sanitized;
			}
		}
		return out;
	} finally {
		seen.delete(value);
	}
}

/**
 * Deep-clone a plain object while stripping prototype-pollution keys
 * (`__proto__`, `constructor`, `prototype`) at every nesting level.
 * Returns `undefined` when `value` is not a plain object.
 */
export function sanitizeOpenAIObject(
	value: unknown,
	maxDepth: number = MAX_SANITIZE_DEPTH,
): Record<string, unknown> | undefined {
	if (!isPlainRecord(value)) return undefined;
	const cappedDepth = Number.isSafeInteger(maxDepth) && maxDepth > 0 ? Math.min(maxDepth, MAX_SANITIZE_DEPTH) : MAX_SANITIZE_DEPTH;
	const sanitized = sanitizeJsonValue(value, cappedDepth, new WeakSet<object>());
	return isPlainRecord(sanitized) ? sanitized : undefined;
}

/** Validate a non-negative safe-integer wire index (choice or tool_call index). */
export function parseOpenAIIndex(value: unknown): number | undefined {
	if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) return undefined;
	return value === 0 ? 0 : value;
}

function sanitizeTokenCounter(value: unknown): number | undefined {
	if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) return undefined;
	return value === 0 ? 0 : value;
}

/**
 * Validate and sanitize an OpenAI `usage` object.
 * Drops negative, non-finite (`NaN`/`±Infinity`), fractional, and non-numeric counters.
 * Returns `undefined` when `raw` is not a plain object.
 */
export function sanitizeOpenAIUsage(raw: unknown): ChatCompletionUsage | undefined {
	if (!isPlainRecord(raw)) return undefined;
	const out: ChatCompletionUsage = {};

	const prompt = sanitizeTokenCounter(own(raw, "prompt_tokens"));
	if (prompt !== undefined) out.prompt_tokens = prompt;

	const completion = sanitizeTokenCounter(own(raw, "completion_tokens"));
	if (completion !== undefined) out.completion_tokens = completion;

	const total = sanitizeTokenCounter(own(raw, "total_tokens"));
	if (total !== undefined) out.total_tokens = total;

	const promptDetails = own(raw, "prompt_tokens_details");
	if (isPlainRecord(promptDetails)) {
		const cached = sanitizeTokenCounter(own(promptDetails, "cached_tokens"));
		if (cached !== undefined) out.prompt_tokens_details = { cached_tokens: cached };
	}

	const completionDetails = own(raw, "completion_tokens_details");
	if (isPlainRecord(completionDetails)) {
		const reasoning = sanitizeTokenCounter(own(completionDetails, "reasoning_tokens"));
		if (reasoning !== undefined) out.completion_tokens_details = { reasoning_tokens: reasoning };
	}

	return out;
}

/**
 * Parse and sanitize accumulated OpenAI tool-call `function.arguments` JSON.
 * Never throws; returns a validated prototype-safe object on success, or an
 * error result with the `{ __parseError, __rawJson }` sentinel on truncated/invalid JSON.
 */
export function parseOpenAIToolArguments(partialJson: string): OpenAIToolArgumentsResult {
	const trimmed = partialJson.trim();
	if (trimmed === "") return { ok: true, value: {} };
	let parsed: unknown;
	try {
		parsed = JSON.parse(trimmed) as unknown;
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		return {
			ok: false,
			error: message,
			rawJson: partialJson,
			sentinel: { __parseError: message, __rawJson: partialJson },
		};
	}
	const sanitized = sanitizeOpenAIObject(parsed);
	if (!sanitized) {
		const message = "Tool call arguments must be a JSON object";
		return {
			ok: false,
			error: message,
			rawJson: partialJson,
			sentinel: { __parseError: message, __rawJson: partialJson },
		};
	}
	return { ok: true, value: sanitized };
}

/** Validate a single `delta.tool_calls[i]` entry. */
export function parseOpenAIToolCallDelta(raw: unknown): OpenAIWireParseResult<ChunkToolCallDelta> {
	if (!isPlainRecord(raw)) {
		return { ok: false, error: "tool_call delta must be an object" };
	}
	const out: ChunkToolCallDelta = {};

	const rawIndex = own(raw, "index");
	if (rawIndex !== undefined && rawIndex !== null) {
		const index = parseOpenAIIndex(rawIndex);
		if (index === undefined) {
			return { ok: false, error: "tool_call delta index must be a non-negative integer" };
		}
		out.index = index;
	}

	const rawId = own(raw, "id");
	if (rawId !== undefined) {
		if (rawId !== null && typeof rawId !== "string") {
			return { ok: false, error: "tool_call delta id must be string or null" };
		}
		out.id = rawId;
	}

	const rawType = own(raw, "type");
	if (rawType !== undefined && rawType !== null) {
		if (rawType !== "function") {
			return { ok: false, error: `Unsupported tool_call delta type: ${String(rawType)}` };
		}
		out.type = rawType;
	}

	const rawFn = own(raw, "function");
	if (rawFn !== undefined && rawFn !== null) {
		if (!isPlainRecord(rawFn)) {
			return { ok: false, error: "tool_call delta function must be an object" };
		}
		const fn: { name?: string | null; arguments?: string | null } = {};
		const rawName = own(rawFn, "name");
		if (rawName !== undefined) {
			if (rawName !== null && typeof rawName !== "string") {
				return { ok: false, error: "tool_call delta function.name must be string or null" };
			}
			fn.name = rawName;
		}
		const rawArgs = own(rawFn, "arguments");
		if (rawArgs !== undefined) {
			if (rawArgs !== null && typeof rawArgs !== "string") {
				return { ok: false, error: "tool_call delta function.arguments must be string or null" };
			}
			fn.arguments = rawArgs;
		}
		out.function = fn;
	}

	return { ok: true, value: out };
}

/** Validate a single `choices[i]` entry in a streamed chunk. */
export function parseOpenAIChoice(raw: unknown): OpenAIWireParseResult<ChunkChoice> {
	if (!isPlainRecord(raw)) {
		return { ok: false, error: "choice must be an object" };
	}
	const out: ChunkChoice = {};

	const rawIndex = own(raw, "index");
	if (rawIndex !== undefined && rawIndex !== null) {
		const index = parseOpenAIIndex(rawIndex);
		if (index === undefined) {
			return { ok: false, error: "choice index must be a non-negative integer" };
		}
		out.index = index;
	}

	const rawFinishReason = own(raw, "finish_reason");
	if (rawFinishReason !== undefined) {
		if (rawFinishReason !== null && typeof rawFinishReason !== "string") {
			return { ok: false, error: "choice finish_reason must be string or null" };
		}
		out.finish_reason = rawFinishReason;
	}

	const rawDelta = own(raw, "delta");
	if (rawDelta !== undefined) {
		if (rawDelta === null) {
			out.delta = null;
		} else {
			if (!isPlainRecord(rawDelta)) {
				return { ok: false, error: "choice delta must be an object or null" };
			}
			const delta: NonNullable<ChunkChoice["delta"]> = {};

			const rawRole = own(rawDelta, "role");
			if (rawRole !== undefined && rawRole !== null) {
				if (typeof rawRole !== "string") {
					return { ok: false, error: "choice delta.role must be a string" };
				}
				delta.role = rawRole;
			}

			const rawContent = own(rawDelta, "content");
			if (rawContent !== undefined) {
				if (rawContent !== null && typeof rawContent !== "string") {
					return { ok: false, error: "choice delta.content must be string or null" };
				}
				delta.content = rawContent;
			}

			const rawReasoningContent = own(rawDelta, "reasoning_content");
			if (rawReasoningContent !== undefined) {
				if (rawReasoningContent !== null && typeof rawReasoningContent !== "string") {
					return { ok: false, error: "choice delta.reasoning_content must be string or null" };
				}
				delta.reasoning_content = rawReasoningContent;
			}

			const rawReasoning = own(rawDelta, "reasoning");
			if (rawReasoning !== undefined) {
				if (rawReasoning !== null && typeof rawReasoning !== "string") {
					return { ok: false, error: "choice delta.reasoning must be string or null" };
				}
				delta.reasoning = rawReasoning;
			}

			const rawToolCalls = own(rawDelta, "tool_calls");
			if (rawToolCalls !== undefined) {
				if (rawToolCalls === null) {
					delta.tool_calls = null;
				} else {
					if (!Array.isArray(rawToolCalls)) {
						return { ok: false, error: "choice delta.tool_calls must be an array or null" };
					}
					const calls: ChunkToolCallDelta[] = [];
					for (let i = 0; i < rawToolCalls.length; i++) {
						const parsedCall = parseOpenAIToolCallDelta(rawToolCalls[i]);
						if (!parsedCall.ok) {
							return { ok: false, error: `choice delta.tool_calls[${i}]: ${parsedCall.error}` };
						}
						calls.push(parsedCall.value);
					}
					delta.tool_calls = calls;
				}
			}

			out.delta = delta;
		}
	}

	return { ok: true, value: out };
}

/** Validate an in-band chunk `error` payload. */
export function parseOpenAIChunkError(raw: unknown): OpenAIWireParseResult<ChunkError> {
	if (typeof raw === "string") {
		return { ok: true, value: { message: raw } };
	}
	if (!isPlainRecord(raw)) {
		return { ok: false, error: "chunk error must be an object or string" };
	}
	const out: ChunkError = {};

	const rawMessage = own(raw, "message");
	if (rawMessage !== undefined && rawMessage !== null) {
		if (typeof rawMessage !== "string") {
			return { ok: false, error: "chunk error.message must be a string" };
		}
		out.message = rawMessage;
	}

	const rawType = own(raw, "type");
	if (rawType !== undefined) {
		if (rawType !== null && typeof rawType !== "string") {
			return { ok: false, error: "chunk error.type must be string or null" };
		}
		out.type = rawType;
	}

	const rawCode = own(raw, "code");
	if (rawCode !== undefined) {
		if (rawCode !== null && typeof rawCode !== "string" && (typeof rawCode !== "number" || !Number.isFinite(rawCode))) {
			return { ok: false, error: "chunk error.code must be string, finite number, or null" };
		}
		out.code = rawCode;
	}

	return { ok: true, value: out };
}

/** Validate a parsed untrusted OpenAI Chat Completions chunk at the wire boundary. */
export function parseOpenAIChatChunk(raw: unknown): OpenAIWireParseResult<ChatCompletionChunk> {
	if (!isPlainRecord(raw)) {
		return { ok: false, error: "OpenAI chunk must be a JSON object" };
	}
	const out: ChatCompletionChunk = {};

	const rawId = own(raw, "id");
	if (rawId !== undefined && rawId !== null) {
		if (typeof rawId !== "string") return { ok: false, error: "chunk id must be a string" };
		out.id = rawId;
	}

	const rawModel = own(raw, "model");
	if (rawModel !== undefined && rawModel !== null) {
		if (typeof rawModel !== "string") return { ok: false, error: "chunk model must be a string" };
		out.model = rawModel;
	}

	const rawError = own(raw, "error");
	if (rawError !== undefined && rawError !== null) {
		const parsedErr = parseOpenAIChunkError(rawError);
		if (!parsedErr.ok) return parsedErr;
		out.error = parsedErr.value;
	}

	const rawUsage = own(raw, "usage");
	if (rawUsage !== undefined) {
		if (rawUsage === null) {
			out.usage = null;
		} else {
			const sanitized = sanitizeOpenAIUsage(rawUsage);
			if (!sanitized) return { ok: false, error: "chunk usage must be an object or null" };
			out.usage = sanitized;
		}
	}

	const rawChoices = own(raw, "choices");
	if (rawChoices !== undefined && rawChoices !== null) {
		if (!Array.isArray(rawChoices)) {
			return { ok: false, error: "chunk choices must be an array" };
		}
		const choices: ChunkChoice[] = [];
		for (let i = 0; i < rawChoices.length; i++) {
			const parsedChoice = parseOpenAIChoice(rawChoices[i]);
			if (!parsedChoice.ok) {
				return { ok: false, error: `chunk choices[${i}]: ${parsedChoice.error}` };
			}
			choices.push(parsedChoice.value);
		}
		out.choices = choices;
	}

	return { ok: true, value: out };
}

/** Parse and validate a raw OpenAI SSE JSON chunk string without throwing. */
export function parseOpenAIChatChunkJson(rawJson: string): OpenAIWireParseResult<ChatCompletionChunk> {
	let parsed: unknown;
	try {
		parsed = JSON.parse(rawJson) as unknown;
	} catch (error) {
		return {
			ok: false,
			error: `Malformed OpenAI SSE JSON: ${error instanceof Error ? error.message : String(error)}`,
		};
	}
	return parseOpenAIChatChunk(parsed);
}

/** Parse an OpenAI SSE `data:` frame, recognizing `[DONE]` and validating chunk JSON. */
export function parseOpenAIChatSseData(rawData: string): OpenAISseDataResult {
	if (rawData.trim() === "[DONE]") {
		return { kind: "done" };
	}
	const parsed = parseOpenAIChatChunkJson(rawData);
	if (!parsed.ok) return { kind: "invalid", error: parsed.error };
	return { kind: "chunk", chunk: parsed.value };
}

export interface OpenAIAccumulatedToolCall {
	wireIndex: number | undefined;
	id: string;
	name: string;
	partialJson: string;
	arguments?: Record<string, unknown>;
	parseError?: string;
}

export interface OpenAIAccumulatedUsage {
	input: number;
	output: number;
	cacheRead: number;
	reasoningTokens: number;
	totalTokens: number;
}

/**
 * Pure state machine that safely accumulates validated OpenAI Chat Completions chunks.
 * Handles interleaved/out-of-order/missing/reused tool-call indices, truncated argument
 * JSON, prototype pollution, and non-finite/negative usage counters without corrupting state.
 */
export class OpenAIChatWireAccumulator {
	readonly toolCalls: OpenAIAccumulatedToolCall[] = [];
	readonly #slotByIndex = new Map<number, OpenAIAccumulatedToolCall>();
	readonly usage: OpenAIAccumulatedUsage = { input: 0, output: 0, cacheRead: 0, reasoningTokens: 0, totalTokens: 0 };
	text = "";
	thinking = "";
	finishReason: string | undefined;
	sawDone = false;
	wireError: ChunkError | undefined;

	#mergeUsage(usage: ChatCompletionUsage | null | undefined): void {
		const sanitized = sanitizeOpenAIUsage(usage);
		if (!sanitized) return;
		if (sanitized.prompt_tokens_details?.cached_tokens != null) {
			this.usage.cacheRead = sanitized.prompt_tokens_details.cached_tokens;
		}
		if (sanitized.prompt_tokens != null) {
			this.usage.input = Math.max(0, sanitized.prompt_tokens - this.usage.cacheRead);
		}
		if (sanitized.completion_tokens != null) {
			this.usage.output = sanitized.completion_tokens;
		}
		if (sanitized.completion_tokens_details?.reasoning_tokens != null) {
			this.usage.reasoningTokens = sanitized.completion_tokens_details.reasoning_tokens;
		}
		this.usage.totalTokens = this.usage.input + this.usage.output + this.usage.cacheRead;
	}

	#findToolSlot(index: number | undefined, id: string | null | undefined): OpenAIAccumulatedToolCall | undefined {
		let slot = index === undefined ? undefined : this.#slotByIndex.get(index);
		if (!slot && id) {
			slot = this.toolCalls.find((candidate) => candidate.id === id);
		}
		// Argument-only continuation without an index or id continues the newest call.
		if (!slot && index === undefined && !id) {
			slot = this.toolCalls.at(-1);
		}
		// Reused index with a different non-empty id opens a new call instead of colliding.
		if (slot && id && slot.id && slot.id !== id) {
			return undefined;
		}
		return slot;
	}

	applySseData(rawData: string): OpenAISseDataResult {
		const res = parseOpenAIChatSseData(rawData);
		if (res.kind === "done") {
			this.sawDone = true;
			return res;
		}
		if (res.kind === "invalid") return res;
		this.applyChunk(res.chunk);
		return res;
	}

	applyJson(rawJson: string): OpenAIWireParseResult<ChatCompletionChunk> {
		const res = parseOpenAIChatChunkJson(rawJson);
		if (!res.ok) return res;
		this.applyChunk(res.value);
		return res;
	}

	apply(raw: unknown): OpenAIWireParseResult<ChatCompletionChunk> {
		const res = parseOpenAIChatChunk(raw);
		if (!res.ok) return res;
		this.applyChunk(res.value);
		return res;
	}

	applyChunk(chunk: ChatCompletionChunk): void {
		if (chunk.error) {
			this.wireError = chunk.error;
			return;
		}
		if (chunk.usage) {
			this.#mergeUsage(chunk.usage);
		}
		const choice = chunk.choices?.[0];
		if (!choice) return;
		const delta = choice.delta;
		if (delta) {
			const reasoning = delta.reasoning_content || delta.reasoning;
			if (reasoning) this.thinking += reasoning;
			if (delta.content) this.text += delta.content;
			if (delta.tool_calls?.length) {
				for (const piece of delta.tool_calls) {
					const safeIndex = piece.index === undefined ? undefined : parseOpenAIIndex(piece.index);
					if (piece.index !== undefined && safeIndex === undefined) continue;
					let slot = this.#findToolSlot(safeIndex, piece.id);
					if (!slot) {
						slot = {
							wireIndex: safeIndex,
							id: piece.id ?? "",
							name: "",
							partialJson: "",
						};
						this.toolCalls.push(slot);
						if (safeIndex !== undefined) this.#slotByIndex.set(safeIndex, slot);
					}
					if (piece.id && !slot.id) slot.id = piece.id;
					if (piece.function?.name) slot.name += piece.function.name;
					if (typeof piece.function?.arguments === "string" && piece.function.arguments !== "") {
						slot.partialJson += piece.function.arguments;
					}
				}
			}
		}
		if (choice.finish_reason) {
			this.finishReason = choice.finish_reason;
		}
	}

	/** Finalize accumulated tool-call argument strings into prototype-safe objects or sentinels. */
	finalizeToolCalls(): OpenAIAccumulatedToolCall[] {
		for (const slot of this.toolCalls) {
			const parsed = parseOpenAIToolArguments(slot.partialJson);
			if (parsed.ok) {
				slot.arguments = parsed.value;
				slot.parseError = undefined;
			} else {
				slot.arguments = parsed.sentinel;
				slot.parseError = parsed.error;
			}
		}
		return this.toolCalls;
	}
}
