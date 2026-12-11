/**
 * Anthropic Messages API wire shapes (request params + SSE events), SDK-free.
 *
 * Design adapted from oh-my-pi (omp) packages/ai providers/anthropic-wire.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Only the
 * subset this adapter sends or reads is modelled.
 */

export type CacheControlEphemeral = { type: "ephemeral" };

export type Base64ImageSource = { type: "base64"; media_type: string; data: string };

export type TextBlockParam = { type: "text"; text: string; cache_control?: CacheControlEphemeral };

export type ImageBlockParam = { type: "image"; source: Base64ImageSource; cache_control?: CacheControlEphemeral };

export type ThinkingBlockParam = { type: "thinking"; thinking: string; signature: string };

export type RedactedThinkingBlockParam = { type: "redacted_thinking"; data: string };

export type ToolUseBlockParam = {
	type: "tool_use";
	id: string;
	name: string;
	input: Record<string, unknown>;
	cache_control?: CacheControlEphemeral;
};

export type ToolResultBlockParam = {
	type: "tool_result";
	tool_use_id: string;
	content: Array<TextBlockParam | ImageBlockParam>;
	is_error?: boolean;
	cache_control?: CacheControlEphemeral;
};

export type ContentBlockParam =
	| TextBlockParam
	| ImageBlockParam
	| ThinkingBlockParam
	| RedactedThinkingBlockParam
	| ToolUseBlockParam
	| ToolResultBlockParam;

export type MessageParam = { role: "user" | "assistant"; content: ContentBlockParam[] };

export type ToolParam = {
	name: string;
	description: string;
	input_schema: Record<string, unknown>;
	strict?: boolean;
};

export type ThinkingConfigParam = { type: "enabled"; budget_tokens: number } | { type: "disabled" };

export type MessageCreateParamsStreaming = {
	model: string;
	max_tokens: number;
	messages: MessageParam[];
	system?: TextBlockParam[];
	tools?: ToolParam[];
	thinking?: ThinkingConfigParam;
	temperature?: number;
	metadata?: { user_id?: string };
	stream: true;
};

export type WireUsage = {
	input_tokens?: number | null;
	output_tokens?: number | null;
	cache_read_input_tokens?: number | null;
	cache_creation_input_tokens?: number | null;
};

export type WireContentBlock =
	| { type: "text"; text: string }
	| { type: "thinking"; thinking: string; signature?: string }
	| { type: "redacted_thinking"; data: string }
	| { type: "tool_use"; id: string; name: string; input: Record<string, unknown> };

export type WireDelta =
	| { type: "text_delta"; text: string }
	| { type: "thinking_delta"; thinking: string }
	| { type: "signature_delta"; signature: string }
	| { type: "input_json_delta"; partial_json: string };

export type WireErrorBody = { type: "error"; error: { type: string; message: string } };

export type MessageStreamEvent =
	| { type: "message_start"; message: { id: string; model: string; usage: WireUsage } }
	| { type: "content_block_start"; index: number; content_block: WireContentBlock }
	| { type: "content_block_delta"; index: number; delta: WireDelta }
	| { type: "content_block_stop"; index: number }
	| { type: "message_delta"; delta: { stop_reason: string | null }; usage?: WireUsage }
	| { type: "message_stop" }
	| { type: "ping" }
	| WireErrorBody;

export const ANTHROPIC_VERSION = "2023-06-01";

const DANGEROUS_OBJECT_KEYS = new Set(["__proto__", "constructor", "prototype"]);
const MAX_SANITIZE_DEPTH = 64;

export type AnthropicWireParseResult<T = MessageStreamEvent> =
	| { ok: true; value: T }
	| { ok: false; error: string };

export type AnthropicToolInputResult =
	| { ok: true; value: Record<string, unknown> }
	| { ok: false; error: string; rawJson: string };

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
export function sanitizeAnthropicObject(
	value: unknown,
	maxDepth: number = MAX_SANITIZE_DEPTH,
): Record<string, unknown> | undefined {
	if (!isPlainRecord(value)) return undefined;
	const cappedDepth = Number.isSafeInteger(maxDepth) && maxDepth > 0 ? Math.min(maxDepth, MAX_SANITIZE_DEPTH) : MAX_SANITIZE_DEPTH;
	const sanitized = sanitizeJsonValue(value, cappedDepth, new WeakSet<object>());
	return isPlainRecord(sanitized) ? sanitized : undefined;
}

/** Validate a non-negative safe-integer wire block index. */
export function parseAnthropicBlockIndex(value: unknown): number | undefined {
	if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) return undefined;
	return value === 0 ? 0 : value;
}

function sanitizeTokenCounter(value: unknown): number | undefined {
	if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) return undefined;
	return value === 0 ? 0 : value;
}

/**
 * Validate and sanitize an Anthropic `usage` object.
 * Drops negative, non-finite (`NaN`/`±Infinity`), fractional, and non-numeric counters.
 * Returns `undefined` when `raw` is not a plain object.
 */
export function sanitizeAnthropicUsage(raw: unknown): WireUsage | undefined {
	if (!isPlainRecord(raw)) return undefined;
	const out: WireUsage = {};
	const input = sanitizeTokenCounter(own(raw, "input_tokens"));
	if (input !== undefined) out.input_tokens = input;
	const output = sanitizeTokenCounter(own(raw, "output_tokens"));
	if (output !== undefined) out.output_tokens = output;
	const cacheRead = sanitizeTokenCounter(own(raw, "cache_read_input_tokens"));
	if (cacheRead !== undefined) out.cache_read_input_tokens = cacheRead;
	const cacheWrite = sanitizeTokenCounter(own(raw, "cache_creation_input_tokens"));
	if (cacheWrite !== undefined) out.cache_creation_input_tokens = cacheWrite;
	return out;
}

/** Validate an Anthropic `content_block` payload from `content_block_start`. */
export function parseAnthropicContentBlock(raw: unknown): WireContentBlock | undefined {
	if (!isPlainRecord(raw)) return undefined;
	const type = own(raw, "type");
	if (typeof type !== "string") return undefined;

	switch (type) {
		case "text": {
			const text = own(raw, "text");
			if (typeof text !== "string") return undefined;
			return { type: "text", text };
		}
		case "thinking": {
			const thinking = own(raw, "thinking");
			const signature = own(raw, "signature");
			if (typeof thinking !== "string") return undefined;
			if (signature !== undefined && typeof signature !== "string") return undefined;
			return signature !== undefined ? { type: "thinking", thinking, signature } : { type: "thinking", thinking };
		}
		case "redacted_thinking": {
			const data = own(raw, "data");
			if (typeof data !== "string") return undefined;
			return { type: "redacted_thinking", data };
		}
		case "tool_use": {
			const id = own(raw, "id");
			const name = own(raw, "name");
			const rawInput = own(raw, "input");
			if (typeof id !== "string" || typeof name !== "string") return undefined;
			const input = rawInput === undefined ? {} : sanitizeAnthropicObject(rawInput);
			if (!input) return undefined;
			return { type: "tool_use", id, name, input };
		}
		default:
			return undefined;
	}
}

/** Validate an Anthropic `delta` payload from `content_block_delta`. */
export function parseAnthropicDelta(raw: unknown): WireDelta | undefined {
	if (!isPlainRecord(raw)) return undefined;
	const type = own(raw, "type");
	if (typeof type !== "string") return undefined;

	switch (type) {
		case "text_delta": {
			const text = own(raw, "text");
			if (typeof text !== "string") return undefined;
			return { type: "text_delta", text };
		}
		case "thinking_delta": {
			const thinking = own(raw, "thinking");
			if (typeof thinking !== "string") return undefined;
			return { type: "thinking_delta", thinking };
		}
		case "signature_delta": {
			const signature = own(raw, "signature");
			if (typeof signature !== "string") return undefined;
			return { type: "signature_delta", signature };
		}
		case "input_json_delta": {
			const partialJson = own(raw, "partial_json");
			if (typeof partialJson !== "string") return undefined;
			return { type: "input_json_delta", partial_json: partialJson };
		}
		default:
			return undefined;
	}
}

/**
 * Parse and sanitize accumulated tool-use `input_json_delta` text.
 * Never throws; rejects truncated/invalid JSON and non-object roots, and strips
 * prototype-pollution keys from parsed objects.
 */
export function parseAnthropicToolInputJson(rawJson: string): AnthropicToolInputResult {
	const trimmed = rawJson.trim();
	if (trimmed === "") return { ok: true, value: {} };
	let parsed: unknown;
	try {
		parsed = JSON.parse(trimmed) as unknown;
	} catch (error) {
		return {
			ok: false,
			error: error instanceof Error ? error.message : String(error),
			rawJson,
		};
	}
	const sanitized = sanitizeAnthropicObject(parsed);
	if (!sanitized) {
		return { ok: false, error: "Tool use input must be a JSON object", rawJson };
	}
	return { ok: true, value: sanitized };
}

/** Validate a parsed untrusted Anthropic SSE event payload at the wire boundary. */
export function parseAnthropicStreamEvent(raw: unknown): AnthropicWireParseResult<MessageStreamEvent> {
	if (!isPlainRecord(raw)) {
		return { ok: false, error: "Anthropic SSE event must be a JSON object" };
	}
	const type = own(raw, "type");
	if (typeof type !== "string") {
		return { ok: false, error: "Anthropic SSE event missing string type" };
	}

	switch (type) {
		case "message_start": {
			const message = own(raw, "message");
			if (!isPlainRecord(message)) {
				return { ok: false, error: "message_start missing message object" };
			}
			const id = own(message, "id");
			const model = own(message, "model");
			if (typeof id !== "string" || typeof model !== "string") {
				return { ok: false, error: "message_start.message requires string id and model" };
			}
			const rawUsage = own(message, "usage");
			let usage: WireUsage = {};
			if (rawUsage !== undefined && rawUsage !== null) {
				const sanitized = sanitizeAnthropicUsage(rawUsage);
				if (!sanitized) return { ok: false, error: "message_start.message.usage must be an object" };
				usage = sanitized;
			}
			return { ok: true, value: { type: "message_start", message: { id, model, usage } } };
		}
		case "content_block_start": {
			const index = parseAnthropicBlockIndex(own(raw, "index"));
			if (index === undefined) {
				return { ok: false, error: "content_block_start requires non-negative integer index" };
			}
			const contentBlock = parseAnthropicContentBlock(own(raw, "content_block"));
			if (!contentBlock) {
				return { ok: false, error: "content_block_start has invalid content_block" };
			}
			return { ok: true, value: { type: "content_block_start", index, content_block: contentBlock } };
		}
		case "content_block_delta": {
			const index = parseAnthropicBlockIndex(own(raw, "index"));
			if (index === undefined) {
				return { ok: false, error: "content_block_delta requires non-negative integer index" };
			}
			const delta = parseAnthropicDelta(own(raw, "delta"));
			if (!delta) {
				return { ok: false, error: "content_block_delta has invalid delta" };
			}
			return { ok: true, value: { type: "content_block_delta", index, delta } };
		}
		case "content_block_stop": {
			const index = parseAnthropicBlockIndex(own(raw, "index"));
			if (index === undefined) {
				return { ok: false, error: "content_block_stop requires non-negative integer index" };
			}
			return { ok: true, value: { type: "content_block_stop", index } };
		}
		case "message_delta": {
			const delta = own(raw, "delta");
			if (!isPlainRecord(delta)) {
				return { ok: false, error: "message_delta requires delta object" };
			}
			const rawStopReason = own(delta, "stop_reason");
			if (rawStopReason !== undefined && rawStopReason !== null && typeof rawStopReason !== "string") {
				return { ok: false, error: "message_delta.delta.stop_reason must be string or null" };
			}
			const rawUsage = own(raw, "usage");
			let usage: WireUsage | undefined;
			if (rawUsage !== undefined && rawUsage !== null) {
				const sanitized = sanitizeAnthropicUsage(rawUsage);
				if (!sanitized) return { ok: false, error: "message_delta.usage must be an object" };
				usage = sanitized;
			}
			const value: MessageStreamEvent = {
				type: "message_delta",
				delta: { stop_reason: rawStopReason ?? null },
				...(usage !== undefined ? { usage } : {}),
			};
			return { ok: true, value };
		}
		case "message_stop":
			return { ok: true, value: { type: "message_stop" } };
		case "ping":
			return { ok: true, value: { type: "ping" } };
		case "error": {
			const errObj = own(raw, "error");
			if (!isPlainRecord(errObj)) {
				return { ok: false, error: "error event missing error object" };
			}
			const errType = own(errObj, "type");
			const errMessage = own(errObj, "message");
			if (typeof errType !== "string" || typeof errMessage !== "string") {
				return { ok: false, error: "error event requires string error.type and error.message" };
			}
			return { ok: true, value: { type: "error", error: { type: errType, message: errMessage } } };
		}
		default:
			return { ok: false, error: `Unsupported Anthropic SSE event type: ${type}` };
	}
}

/** Parse and validate a raw Anthropic SSE `data:` JSON string without throwing. */
export function parseAnthropicStreamEventJson(rawJson: string): AnthropicWireParseResult<MessageStreamEvent> {
	let parsed: unknown;
	try {
		parsed = JSON.parse(rawJson) as unknown;
	} catch (error) {
		return {
			ok: false,
			error: `Malformed Anthropic SSE JSON: ${error instanceof Error ? error.message : String(error)}`,
		};
	}
	return parseAnthropicStreamEvent(parsed);
}

export type AnthropicAccumulatedBlock =
	| { type: "text"; index: number; text: string; stopped: boolean }
	| { type: "thinking"; index: number; thinking: string; signature: string; stopped: boolean }
	| { type: "redacted_thinking"; index: number; data: string; stopped: boolean }
	| {
			type: "tool_use";
			index: number;
			id: string;
			name: string;
			input: Record<string, unknown>;
			partialJson: string;
			inputParseError?: string;
			stopped: boolean;
	  };

export interface AnthropicAccumulatedUsage {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
	totalTokens: number;
}

/**
 * Pure state machine that safely accumulates validated Anthropic SSE events.
 * Guards against out-of-order/duplicate/missing block indices, mismatched delta
 * types, malformed tool-use JSON, prototype pollution, and non-finite usage counters.
 */
export class AnthropicWireAccumulator {
	readonly blocks = new Map<number, AnthropicAccumulatedBlock>();
	readonly usage: AnthropicAccumulatedUsage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
	messageId: string | undefined;
	model: string | undefined;
	stopReason: string | null = null;
	sawStop = false;
	wireError: { type: string; message: string } | undefined;

	#mergeUsage(usage: WireUsage | undefined): void {
		const sanitized = sanitizeAnthropicUsage(usage);
		if (!sanitized) return;
		if (sanitized.input_tokens != null) this.usage.input = sanitized.input_tokens;
		if (sanitized.output_tokens != null) this.usage.output = sanitized.output_tokens;
		if (sanitized.cache_read_input_tokens != null) this.usage.cacheRead = sanitized.cache_read_input_tokens;
		if (sanitized.cache_creation_input_tokens != null) this.usage.cacheWrite = sanitized.cache_creation_input_tokens;
		this.usage.totalTokens = this.usage.input + this.usage.output + this.usage.cacheRead + this.usage.cacheWrite;
	}

	applyJson(rawJson: string): AnthropicWireParseResult<MessageStreamEvent> {
		const parsed = parseAnthropicStreamEventJson(rawJson);
		if (!parsed.ok) return parsed;
		return this.applyEvent(parsed.value);
	}

	apply(raw: unknown): AnthropicWireParseResult<MessageStreamEvent> {
		const parsed = parseAnthropicStreamEvent(raw);
		if (!parsed.ok) return parsed;
		return this.applyEvent(parsed.value);
	}

	applyEvent(event: MessageStreamEvent): AnthropicWireParseResult<MessageStreamEvent> {
		switch (event.type) {
			case "message_start":
				this.messageId = event.message.id;
				this.model = event.message.model;
				this.#mergeUsage(event.message.usage);
				return { ok: true, value: event };
			case "content_block_start": {
				const safeIndex = parseAnthropicBlockIndex(event.index);
				if (safeIndex === undefined) {
					return { ok: false, error: `Invalid content_block_start index: ${String(event.index)}` };
				}
				if (this.blocks.has(safeIndex)) {
					return { ok: false, error: `Duplicate content_block_start for index ${safeIndex}` };
				}
				const block = event.content_block;
				switch (block.type) {
					case "text":
						this.blocks.set(safeIndex, { type: "text", index: safeIndex, text: block.text, stopped: false });
						break;
					case "thinking":
						this.blocks.set(safeIndex, {
							type: "thinking",
							index: safeIndex,
							thinking: block.thinking,
							signature: block.signature ?? "",
							stopped: false,
						});
						break;
					case "redacted_thinking":
						this.blocks.set(safeIndex, {
							type: "redacted_thinking",
							index: safeIndex,
							data: block.data,
							stopped: false,
						});
						break;
					case "tool_use":
						this.blocks.set(safeIndex, {
							type: "tool_use",
							index: safeIndex,
							id: block.id,
							name: block.name,
							input: sanitizeAnthropicObject(block.input) ?? {},
							partialJson: "",
							stopped: false,
						});
						break;
					default: {
						const _exhaustive: never = block;
						return { ok: false, error: `Unknown block type: ${String(_exhaustive)}` };
					}
				}
				return { ok: true, value: event };
			}
			case "content_block_delta": {
				const safeIndex = parseAnthropicBlockIndex(event.index);
				if (safeIndex === undefined) {
					return { ok: false, error: `Invalid content_block_delta index: ${String(event.index)}` };
				}
				const existing = this.blocks.get(safeIndex);
				if (!existing) {
					return { ok: false, error: `content_block_delta for unstarted index ${safeIndex}` };
				}
				if (existing.stopped) {
					return { ok: false, error: `content_block_delta for already-stopped index ${safeIndex}` };
				}
				const delta = event.delta;
				switch (delta.type) {
					case "text_delta":
						if (existing.type !== "text") {
							return { ok: false, error: `text_delta cannot target ${existing.type} block at index ${safeIndex}` };
						}
						existing.text += delta.text;
						return { ok: true, value: event };
					case "thinking_delta":
						if (existing.type !== "thinking") {
							return { ok: false, error: `thinking_delta cannot target ${existing.type} block at index ${safeIndex}` };
						}
						existing.thinking += delta.thinking;
						return { ok: true, value: event };
					case "signature_delta":
						if (existing.type !== "thinking") {
							return { ok: false, error: `signature_delta cannot target ${existing.type} block at index ${safeIndex}` };
						}
						existing.signature += delta.signature;
						return { ok: true, value: event };
					case "input_json_delta":
						if (existing.type !== "tool_use") {
							return { ok: false, error: `input_json_delta cannot target ${existing.type} block at index ${safeIndex}` };
						}
						existing.partialJson += delta.partial_json;
						return { ok: true, value: event };
					default: {
						const _exhaustive: never = delta;
						return { ok: false, error: `Unknown delta type: ${String(_exhaustive)}` };
					}
				}
			}
			case "content_block_stop": {
				const safeIndex = parseAnthropicBlockIndex(event.index);
				if (safeIndex === undefined) {
					return { ok: false, error: `Invalid content_block_stop index: ${String(event.index)}` };
				}
				const existing = this.blocks.get(safeIndex);
				if (!existing) {
					return { ok: false, error: `content_block_stop for unstarted index ${safeIndex}` };
				}
				if (existing.stopped) {
					return { ok: false, error: `Duplicate content_block_stop for index ${safeIndex}` };
				}
				if (existing.type === "tool_use" && existing.partialJson.trim() !== "") {
					const parsedInput = parseAnthropicToolInputJson(existing.partialJson);
					if (parsedInput.ok) {
						existing.input = parsedInput.value;
					} else {
						existing.inputParseError = parsedInput.error;
						existing.input = {};
					}
				}
				existing.stopped = true;
				return { ok: true, value: event };
			}
			case "message_delta":
				if (event.delta.stop_reason !== null) {
					this.stopReason = event.delta.stop_reason;
				}
				this.#mergeUsage(event.usage);
				return { ok: true, value: event };
			case "message_stop":
				this.sawStop = true;
				return { ok: true, value: event };
			case "ping":
				return { ok: true, value: event };
			case "error":
				this.wireError = { type: event.error.type, message: event.error.message };
				return { ok: true, value: event };
			default: {
				const _exhaustive: never = event;
				return { ok: false, error: `Unsupported event: ${String(_exhaustive)}` };
			}
		}
	}

	/** Return blocks sorted deterministically by wire index. */
	orderedBlocks(): AnthropicAccumulatedBlock[] {
		return [...this.blocks.entries()].sort((a, b) => a[0] - b[0]).map(([, block]) => block);
	}
}
