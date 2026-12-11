/**
 * `anthropic-messages` adapter: ezc Context → POST /v1/messages (stream) → events.
 *
 * Design adapted from oh-my-pi (omp) packages/ai providers/anthropic.ts and
 * anthropic-client.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Like omp, no
 * SDK: raw fetch + SSE. API-key auth only (no OAuth / Claude Code identity).
 */

import { calculateCost } from "../models.ts";
import {
	type AssistantMessage,
	type AssistantMessageEventStream,
	type Context,
	emptyUsage,
	type ImageContent,
	type Model,
	type StopReason,
	type StreamOptions,
	type SimpleStreamOptions,
	type TextContent,
	type ThinkingLevel,
	type ToolCall,
} from "../types.ts";
import { AssistantMessageEventStreamImpl } from "../utils/event-stream.ts";
import { isRetryableStatus, retryDelayMs, sleep } from "../utils/http-retry.ts";
import { parseStreamingJson } from "../utils/json-parse.ts";
import { readServerSentEvents } from "../utils/sse.ts";
import {
	ANTHROPIC_VERSION,
	type ContentBlockParam,
	type ImageBlockParam,
	type MessageCreateParamsStreaming,
	type MessageParam,
	type MessageStreamEvent,
	type TextBlockParam,
	type WireUsage,
} from "./anthropic-wire.ts";

export interface AnthropicOptions extends StreamOptions {
	/** Extended-thinking budget; omitted → thinking disabled. */
	thinkingBudgetTokens?: number;
	/** Upper bound for one backoff sleep (tests pass 0). */
	maxRetryDelayMs?: number;
}

/** Thinking budget per effort level (same figures as omp `ANTHROPIC_THINKING`). */
export const ANTHROPIC_THINKING: Record<ThinkingLevel, number> = {
	minimal: 1024,
	low: 4096,
	medium: 8192,
	high: 16384,
	xhigh: 32768,
};

/** Output headroom kept above the thinking budget when max_tokens is derived. */
export const OUTPUT_FALLBACK_BUFFER = 4000;

const DEFAULT_MAX_RETRIES = 2;
const INTERLEAVED_THINKING_BETA = "interleaved-thinking-2025-05-14";
const RETRYABLE_STREAM_ERRORS: Record<string, true> = { overloaded_error: true, api_error: true, rate_limit_error: true };

/** Wire stop_reason → ezc StopReason (omp mapping; unknown reasons degrade to "stop"). */
export function mapStopReason(reason: string): StopReason {
	switch (reason) {
		case "max_tokens":
		case "model_context_window_exceeded":
			return "length";
		case "tool_use":
			return "toolUse";
		case "refusal":
		case "sensitive":
			return "error";
		default:
			// end_turn, stop_sequence, pause_turn and server-first new reasons.
			return "stop";
	}
}

/** Thrown for SSE `error` events that are safe to retry before content streamed. */
class RetryableStreamError extends Error {}

function imageBlock(image: ImageContent): ImageBlockParam {
	return { type: "image", source: { type: "base64", media_type: image.mimeType, data: image.data } };
}

function userBlocks(content: string | Array<TextContent | ImageContent>): Array<TextBlockParam | ImageBlockParam> {
	if (typeof content === "string") return content.trim() ? [{ type: "text", text: content }] : [];
	const blocks: Array<TextBlockParam | ImageBlockParam> = [];
	for (const part of content) {
		if (part.type === "image") blocks.push(imageBlock(part));
		else if (part.text.trim()) blocks.push({ type: "text", text: part.text });
	}
	return blocks;
}

/** Convert the ezc transcript to Anthropic messages (tool results become user turns). */
export function convertAnthropicMessages(messages: Context["messages"]): MessageParam[] {
	const out: MessageParam[] = [];
	for (const message of messages) {
		if (message.role === "user") {
			const content = userBlocks(message.content);
			if (content.length > 0) out.push({ role: "user", content });
			continue;
		}
		if (message.role === "assistant") {
			// Failed turns carry partial output the API never accepted; do not replay them.
			if (message.stopReason === "error" || message.stopReason === "aborted") continue;
			const content: ContentBlockParam[] = [];
			for (const part of message.content) {
				if (part.type === "text") {
					if (part.text.trim()) content.push({ type: "text", text: part.text });
				} else if (part.type === "thinking") {
					if (part.thinkingSignature) {
						content.push({ type: "thinking", thinking: part.thinking, signature: part.thinkingSignature });
					} else if (part.thinking.trim()) {
						// Unsigned reasoning cannot be replayed as thinking; keep it as plain text.
						content.push({ type: "text", text: part.thinking });
					}
				} else if (part.type === "redactedThinking") {
					content.push({ type: "redacted_thinking", data: part.data });
				} else if (part.type === "toolCall") {
					const replayable = Object.hasOwn(part.arguments, "__parseError") ? {} : part.arguments;
					content.push({ type: "tool_use", id: part.id, name: part.name, input: replayable });
				}
			}
			if (content.length > 0) out.push({ role: "assistant", content });
			continue;
		}
		const resultContent = userBlocks(message.content);
		const block: ContentBlockParam = {
			type: "tool_result",
			tool_use_id: message.toolCallId,
			content: resultContent.length > 0 ? resultContent : [{ type: "text", text: "(no output)" }],
			...(message.isError ? { is_error: true } : {}),
		};
		// Parallel tool results must share one user turn.
		const previous = out.at(-1);
		if (previous?.role === "user" && previous.content.every((part) => part.type === "tool_result")) {
			previous.content.push(block);
		} else {
			out.push({ role: "user", content: [block] });
		}
	}
	return out;
}

/** Mark the newest user turn as a prompt-cache breakpoint. */
function addCacheBreakpoint(messages: MessageParam[]): void {
	for (let i = messages.length; i-- > 0; ) {
		const message = messages[i]!;
		if (message.role !== "user") continue;
		const last = message.content.at(-1);
		if (last && (last.type === "text" || last.type === "image" || last.type === "tool_result")) {
			last.cache_control = { type: "ephemeral" };
		}
		return;
	}
}

export function buildAnthropicParams(
	model: Model,
	context: Context,
	options: AnthropicOptions = {},
): MessageCreateParamsStreaming {
	const messages = convertAnthropicMessages(context.messages);
	addCacheBreakpoint(messages);
	const params: MessageCreateParamsStreaming = {
		model: model.id,
		max_tokens: options.maxTokens ?? model.maxTokens,
		messages,
		stream: true,
	};
	const system = (context.systemPrompt ?? []).filter((text) => text.trim() !== "");
	if (system.length > 0) {
		params.system = system.map((text) => ({ type: "text", text }));
		params.system[params.system.length - 1]!.cache_control = { type: "ephemeral" };
	}
	if (context.tools?.length) {
		params.tools = context.tools.map((tool) => ({
			name: tool.name,
			description: tool.description,
			// Round-trip drops TypeBox's symbol-keyed metadata, leaving plain JSON Schema.
			input_schema: JSON.parse(JSON.stringify(tool.parameters)) as Record<string, unknown>,
			...(tool.strict ? { strict: true } : {}),
		}));
	}
	const budget = options.thinkingBudgetTokens;
	if (model.reasoning && budget !== undefined && budget > 0) {
		params.thinking = { type: "enabled", budget_tokens: budget };
		if (params.max_tokens <= budget) {
			params.max_tokens = Math.min(model.maxTokens, budget + OUTPUT_FALLBACK_BUFFER);
		}
	} else if (options.temperature !== undefined) {
		// The API rejects temperature together with extended thinking.
		params.temperature = options.temperature;
	}
	return params;
}

function buildHeaders(apiKey: string, params: MessageCreateParamsStreaming, extra?: Record<string, string>) {
	const base: Record<string, string> = {
		"content-type": "application/json",
		accept: "text/event-stream",
		"x-api-key": apiKey,
		"anthropic-version": ANTHROPIC_VERSION,
	};
	if (params.thinking?.type === "enabled" && params.tools) base["anthropic-beta"] = INTERLEAVED_THINKING_BETA;
	return { ...base, ...extra };
}

const MAX_ERROR_BODY_BYTES = 65_536;

async function readBoundedText(response: Response, maxBytes: number): Promise<string> {
	if (!response.body) return response.text().catch(() => "");
	const reader = response.body.getReader();
	const decoder = new TextDecoder();
	let bytesRead = 0;
	let out = "";
	try {
		while (bytesRead < maxBytes) {
			const { done, value } = await reader.read();
			if (done) break;
			const remaining = maxBytes - bytesRead;
			const slice = value.byteLength > remaining ? value.subarray(0, remaining) : value;
			out += decoder.decode(slice, { stream: true });
			bytesRead += slice.byteLength;
			if (bytesRead >= maxBytes) {
				await reader.cancel().catch(() => undefined);
				break;
			}
		}
		out += decoder.decode();
	} catch {
		return out;
	} finally {
		reader.releaseLock();
	}
	return out;
}

async function httpErrorMessage(response: Response): Promise<string> {
	const raw = await readBoundedText(response, MAX_ERROR_BODY_BYTES);
	try {
		const body = JSON.parse(raw) as unknown;
		if (body !== null && typeof body === "object" && !Array.isArray(body)) {
			const error = (body as { error?: { type?: string; message?: string } }).error;
			if (error?.message) return `${response.status} ${error.type ?? "error"}: ${error.message}`;
		}
	} catch {}
	return `${response.status} ${response.statusText || "HTTP error"}${raw ? `: ${raw.slice(0, 500)}` : ""}`;
}

function applyUsage(model: Model, draft: AssistantMessage, usage: WireUsage | undefined): void {
	if (!usage) return;
	const target = draft.usage;
	if (usage.input_tokens != null) target.input = usage.input_tokens;
	if (usage.output_tokens != null) target.output = usage.output_tokens;
	if (usage.cache_read_input_tokens != null) target.cacheRead = usage.cache_read_input_tokens;
	if (usage.cache_creation_input_tokens != null) target.cacheWrite = usage.cache_creation_input_tokens;
	target.totalTokens = target.input + target.output + target.cacheRead + target.cacheWrite;
	calculateCost(model, target);
}

interface StreamingToolCall extends ToolCall {
	partialJson: string;
	initialInput?: Record<string, unknown>;
}

function stripStreamingFields(call: StreamingToolCall): ToolCall {
	const { partialJson: _dropJson, initialInput: _dropInput, ...rest } = call;
	return rest;
}

/** Strict final parse for accumulated Anthropic tool JSON; malformed/non-object becomes the validation sentinel. */
function finalArguments(partialJson: string, fallbackInput?: Record<string, unknown>): Record<string, unknown> {
	const text = partialJson.trim();
	if (text === "") {
		if (fallbackInput && typeof fallbackInput === "object" && !Array.isArray(fallbackInput)) {
			return fallbackInput;
		}
		return {};
	}
	try {
		const value = JSON.parse(text) as unknown;
		if (value !== null && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
		return { __parseError: "Tool call arguments must be a JSON object", __rawJson: partialJson };
	} catch (error) {
		return { __parseError: (error as Error).message, __rawJson: partialJson };
	}
}

/** Translate one response's SSE events into ezc events on `stream`. */
async function consumeStream(
	model: Model,
	body: ReadableStream<Uint8Array>,
	draft: AssistantMessage,
	stream: AssistantMessageEventStreamImpl,
	startedAt: number,
	signal: AbortSignal | undefined,
): Promise<void> {
	// Wire block index → position in draft.content.
	const contentIndexByBlock = new Map<number, number>();
	let sawStop = false;
	let rawStopReason: string | undefined;
	for await (const sse of readServerSentEvents(body, signal)) {
		let parsed: unknown;
		try {
			parsed = JSON.parse(sse.data);
		} catch {
			// A container-shaped frame cut off by EOF is a truncated tail; the stop check below decides success.
			if (sse.trailing && /^[{[]/.test(sse.data.trimStart())) break;
			throw new Error(`Malformed SSE chunk from provider: ${sse.data.slice(0, 200)}`);
		}
		if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) continue;
		const event = parsed as MessageStreamEvent;
		switch (event.type) {
			case "message_start":
				applyUsage(model, draft, event.message?.usage);
				break;
			case "content_block_start": {
				const block = event.content_block;
				if (!block || typeof block !== "object") break;
				draft.ttft ??= Date.now() - startedAt;
				const contentIndex = draft.content.length;
				contentIndexByBlock.set(event.index, contentIndex);
				if (block.type === "text") {
					draft.content.push({ type: "text", text: "" });
					stream.push({ type: "text_start", contentIndex, partial: draft });
				} else if (block.type === "thinking") {
					draft.content.push({ type: "thinking", thinking: "", thinkingSignature: "" });
					stream.push({ type: "thinking_start", contentIndex, partial: draft });
				} else if (block.type === "redacted_thinking") {
					draft.content.push({ type: "redactedThinking", data: block.data });
				} else if (block.type === "tool_use") {
					const initialInput =
						block.input && typeof block.input === "object" && !Array.isArray(block.input) ? block.input : undefined;
					const call: StreamingToolCall = {
						type: "toolCall",
						id: block.id,
						name: block.name,
						arguments: initialInput ?? {},
						partialJson: "",
						initialInput,
					};
					draft.content.push(call);
					stream.push({ type: "toolcall_start", contentIndex, partial: draft });
				}
				break;
			}
			case "content_block_delta": {
				const contentIndex = contentIndexByBlock.get(event.index);
				const part = contentIndex === undefined ? undefined : draft.content[contentIndex];
				const delta = event.delta;
				if (contentIndex === undefined || !part || !delta || typeof delta !== "object") break;
				if (delta.type === "text_delta" && part.type === "text") {
					part.text += delta.text;
					stream.push({ type: "text_delta", contentIndex, delta: delta.text, partial: draft });
				} else if (delta.type === "thinking_delta" && part.type === "thinking") {
					part.thinking += delta.thinking;
					stream.push({ type: "thinking_delta", contentIndex, delta: delta.thinking, partial: draft });
				} else if (delta.type === "signature_delta" && part.type === "thinking") {
					part.thinkingSignature = (part.thinkingSignature ?? "") + delta.signature;
				} else if (delta.type === "input_json_delta" && part.type === "toolCall") {
					const call = part as StreamingToolCall;
					call.partialJson += delta.partial_json;
					const repaired = parseStreamingJson(call.partialJson);
					call.arguments =
						repaired && typeof repaired === "object" && !Array.isArray(repaired)
							? (repaired as Record<string, unknown>)
							: {};
					stream.push({ type: "toolcall_delta", contentIndex, delta: delta.partial_json, partial: draft });
				}
				break;
			}
			case "content_block_stop": {
				const contentIndex = contentIndexByBlock.get(event.index);
				const part = contentIndex === undefined ? undefined : draft.content[contentIndex];
				if (contentIndex === undefined || !part) break;
				if (part.type === "text") {
					stream.push({ type: "text_end", contentIndex, content: part.text, partial: draft });
				} else if (part.type === "thinking") {
					stream.push({ type: "thinking_end", contentIndex, content: part.thinking, partial: draft });
				} else if (part.type === "toolCall") {
					const call = part as StreamingToolCall;
					call.arguments = finalArguments(call.partialJson, call.initialInput);
					const finished = stripStreamingFields(call);
					draft.content[contentIndex] = finished;
					stream.push({ type: "toolcall_end", contentIndex, toolCall: finished, partial: draft });
				}
				break;
			}
			case "message_delta":
				if (event.delta?.stop_reason) {
					rawStopReason = event.delta.stop_reason;
					draft.stopReason = mapStopReason(rawStopReason);
				}
				applyUsage(model, draft, event.usage);
				break;
			case "message_stop":
				sawStop = true;
				break;
			case "error": {
				const errType = event.error?.type ?? "error";
				const errMessage = event.error?.message ?? "stream error";
				const message = `${errType}: ${errMessage}`;
				if (Object.hasOwn(RETRYABLE_STREAM_ERRORS, errType)) throw new RetryableStreamError(message);
				throw new Error(message);
			}
			case "ping":
				break;
		}
	}
	if (!sawStop && rawStopReason === undefined) {
		throw new Error("Anthropic stream ended before message_stop");
	}
	if (draft.stopReason === "error") {
		throw new Error(`Anthropic stream ended with stop_reason: ${rawStopReason}`);
	}
}

export function streamAnthropic(
	model: Model,
	context: Context,
	options: AnthropicOptions = {},
): AssistantMessageEventStream {
	const stream = new AssistantMessageEventStreamImpl();
	const startedAt = Date.now();
	const draft: AssistantMessage = {
		role: "assistant",
		content: [],
		api: model.api,
		provider: model.provider,
		model: model.id,
		usage: emptyUsage(),
		stopReason: "stop",
		timestamp: startedAt,
	};
	const signal = options.signal;

	const run = async () => {
		stream.push({ type: "start", partial: draft });
		try {
			if (signal?.aborted) throw signal.reason ?? new Error("Request was aborted");
			const apiKey = typeof options.apiKey === "string" ? options.apiKey.trim() : "";
			if (!apiKey) throw new Error(`No API key for provider "${model.provider}"`);
			const params = buildAnthropicParams(model, context, options);
			const fetchFn = options.fetch ?? fetch;
			const maxRetries = Math.max(0, options.maxRetries ?? DEFAULT_MAX_RETRIES);
			const delayCap = options.maxRetryDelayMs ?? 60_000;
			const endpoint = `${model.baseUrl.replace(/\/+$/, "")}/v1/messages`;
			const init: RequestInit = {
				method: "POST",
				headers: buildHeaders(apiKey, params, options.headers),
				body: JSON.stringify(params),
				signal,
			};
			for (let attempt = 0; ; attempt++) {
				if (signal?.aborted) throw signal.reason ?? new Error("Request was aborted");
				const response = await fetchFn(endpoint, init);
				if (!response.ok) {
					if (attempt < maxRetries && isRetryableStatus(response)) {
						await response.body?.cancel().catch(() => undefined);
						await sleep(retryDelayMs(attempt, response.headers, delayCap), signal);
						continue;
					}
					throw new Error(await httpErrorMessage(response));
				}
				if (!response.body) {
					throw new Error(`${response.status} ${response.statusText || "HTTP error"}: empty response body`);
				}
				try {
					await consumeStream(model, response.body, draft, stream, startedAt, signal);
					break;
				} catch (error) {
					// Retry transient stream errors only while nothing has been shown yet.
					if (!(error instanceof RetryableStreamError) || draft.content.length > 0 || attempt >= maxRetries) {
						throw error;
					}
					await response.body.cancel().catch(() => undefined);
					draft.usage = emptyUsage();
					draft.stopReason = "stop";
					await sleep(retryDelayMs(attempt, undefined, delayCap), signal);
				}
			}
			if (signal?.aborted) throw new Error("aborted after stream end");
			draft.duration = Date.now() - startedAt;
			const reason = draft.stopReason as "stop" | "length" | "toolUse";
			stream.push({ type: "done", reason, message: draft });
		} catch (error) {
			const aborted = signal?.aborted === true;
			draft.stopReason = aborted ? "aborted" : "error";
			draft.errorMessage = aborted ? "Request was aborted" : error instanceof Error ? error.message : String(error);
			// Drop the private accumulator from tool calls cut off mid-stream.
			draft.content = draft.content.map((part) => {
				if (part.type !== "toolCall" || !("partialJson" in part)) return part;
				return stripStreamingFields(part as StreamingToolCall);
			});
			draft.duration = Date.now() - startedAt;
			stream.push({ type: "error", reason: draft.stopReason, error: draft });
		}
	};
	void run();
	return stream;
}

/** `streamSimple` entry: maps `reasoning` effort to a thinking budget. */
export function streamSimpleAnthropic(
	model: Model,
	context: Context,
	options: SimpleStreamOptions = {},
): AssistantMessageEventStream {
	const { reasoning, ...rest } = options;
	const budget =
		typeof reasoning === "string" && Object.hasOwn(ANTHROPIC_THINKING, reasoning)
			? ANTHROPIC_THINKING[reasoning as ThinkingLevel]
			: undefined;
	return streamAnthropic(model, context, { ...(rest as AnthropicOptions), thinkingBudgetTokens: budget });
}
