/**
 * `openai-chat` adapter: ezc Context → POST {baseUrl}/chat/completions (stream) → events.
 *
 * Design adapted from oh-my-pi (omp) packages/ai providers/openai-completions.ts,
 * openai-chat-wire.ts and openai-shared.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Like omp, no
 * SDK: raw fetch + SSE. Serves hosted OpenAI and OpenAI-compatible local
 * servers (Ollama, vLLM, LM Studio). API-key auth only; no OAuth.
 */

import { getEnvApiKeyName, isKeylessProvider } from "../env-api-key.ts";
import { calculateCost } from "../models.ts";
import {
	type AssistantMessage,
	type AssistantMessageEventStream,
	type Context,
	emptyUsage,
	type ImageContent,
	type Model,
	type SimpleStreamOptions,
	type StopReason,
	type StreamOptions,
	type TextContent,
	type ToolCall,
} from "../types.ts";
import { AssistantMessageEventStreamImpl } from "../utils/event-stream.ts";
import { isRetryableStatus, retryDelayMs, sleep } from "../utils/http-retry.ts";
import { readServerSentEvents } from "../utils/sse.ts";
import type {
	ChatCompletionChunk,
	ChatCompletionCreateParamsStreaming,
	ChatCompletionUsage,
	ChatContentPart,
	ChatMessageParam,
	ChatToolCallParam,
	ReasoningEffort,
} from "./openai-chat-wire.ts";

export interface OpenAIChatOptions extends StreamOptions {
	/** Sent as `reasoning_effort` to reasoning-capable models; omitted → server default. */
	reasoningEffort?: ReasoningEffort;
	/** Upper bound for one backoff sleep (tests pass 0). */
	maxRetryDelayMs?: number;
}

const DEFAULT_MAX_RETRIES = 2;
/** OpenAI rejects tool-call ids longer than this. */
const MAX_TOOL_CALL_ID_LENGTH = 40;
const IMAGE_PLACEHOLDER = "[image omitted: the selected model does not accept images]";
const RETRYABLE_STREAM_ERRORS: Record<string, true> = {
	rate_limit_exceeded: true,
	rate_limit_error: true,
	server_error: true,
	overloaded_error: true,
	service_unavailable: true,
};

/**
 * Wire `finish_reason` → ezc stop reason. Case-folded because some gateways
 * relay native uppercase reasons; `content_filter` and unknown failure
 * reasons surface as errors, any other unknown reason as a plain stop.
 */
export function mapFinishReason(reason: string): { stopReason: StopReason; errorMessage?: string } {
	switch (reason.toLowerCase()) {
		case "length":
		case "max_tokens":
			return { stopReason: "length" };
		case "tool_calls":
		case "function_call":
			return { stopReason: "toolUse" };
		case "content_filter":
			return { stopReason: "error", errorMessage: "Provider finish_reason: content_filter" };
		case "error":
		case "network_error":
			return { stopReason: "error", errorMessage: `Provider finish_reason: ${reason}` };
		default:
			// stop, end and server-first new reasons.
			return { stopReason: "stop" };
	}
}

/** Plain-text throttle/overload wording that gateways stream as a non-JSON `data:` frame (omp's in-band retryable text set). */
const IN_BAND_RETRYABLE_TEXT =
	/\brate.?limit|too many requests|too\s+many\s+concurren|service.{0,20}unavailable|temporarily\s+unavailable|server.?error|internal.?error|overloaded|capacity|throttl|retry\s+(?:your\s+)?request|please\s+retry/i;

/** Thrown for in-band stream errors that are safe to retry before content streamed. */
class RetryableStreamError extends Error {}

/** Tool-call ids must be 1-40 chars of [A-Za-z0-9_-]; the mapping is deterministic so results still match calls. */
function wireToolCallId(id: string): string {
	return id.replace(/[^A-Za-z0-9_-]/g, "_").slice(0, MAX_TOOL_CALL_ID_LENGTH) || "call";
}

function imagePart(image: ImageContent): ChatContentPart {
	const url = `data:${image.mimeType};base64,${image.data}`;
	const detail = image.detail === "low" || image.detail === "high" || image.detail === "auto" ? image.detail : undefined;
	return { type: "image_url", image_url: detail ? { url, detail } : { url } };
}

function userContent(model: Model, content: string | Array<TextContent | ImageContent>): string | ChatContentPart[] {
	if (typeof content === "string") return content;
	const acceptsImages = model.input.includes("image");
	const parts: ChatContentPart[] = [];
	const texts: string[] = [];
	for (const part of content) {
		if (part.type === "image") {
			parts.push(acceptsImages ? imagePart(part) : { type: "text", text: IMAGE_PLACEHOLDER });
		} else if (part.text.trim()) {
			parts.push({ type: "text", text: part.text });
		}
	}
	for (const part of parts) if (part.type === "text") texts.push(part.text);
	// Text-only turns go out as a plain string: older local servers reject the array form.
	return texts.length === parts.length ? texts.join("\n") : parts;
}

function toolCallParam(call: ToolCall): ChatToolCallParam {
	// A sentinel from unparseable arguments must not be replayed; the server would see invalid JSON.
	const replayable = Object.hasOwn(call.arguments, "__parseError") ? {} : call.arguments;
	return {
		id: wireToolCallId(call.id),
		type: "function",
		function: { name: call.name, arguments: JSON.stringify(replayable) },
	};
}

/** Convert the ezc transcript to Chat Completions messages. */
export function convertOpenAIMessages(model: Model, context: Context): ChatMessageParam[] {
	const out: ChatMessageParam[] = [];
	const system = (context.systemPrompt ?? []).filter((text) => text.trim() !== "").join("\n\n");
	if (system) {
		// Hosted reasoning models take the `developer` role; local chat templates only know `system`.
		out.push({ role: model.reasoning && model.provider === "openai" ? "developer" : "system", content: system });
	}
	const acceptsImages = model.input.includes("image");
	for (let i = 0; i < context.messages.length; i++) {
		const message = context.messages[i]!;
		if (message.role === "user") {
			const content = userContent(model, message.content);
			if (content.length > 0) out.push({ role: "user", content });
			continue;
		}
		if (message.role === "assistant") {
			// Failed turns carry partial output the API never accepted; do not replay them.
			if (message.stopReason === "error" || message.stopReason === "aborted") continue;
			// Reasoning is not replayable on Chat Completions; only text and tool calls go back.
			const text = message.content
				.filter((part): part is TextContent => part.type === "text" && part.text.trim() !== "")
				.map((part) => part.text)
				.join("\n");
			const calls = message.content.filter((part): part is ToolCall => part.type === "toolCall");
			if (!text && calls.length === 0) continue;
			out.push({
				role: "assistant",
				content: text || null,
				...(calls.length > 0 ? { tool_calls: calls.map(toolCallParam) } : {}),
			});
			continue;
		}
		// Tool results: one `tool` message each; images (unsupported inside `tool`) follow in one user turn.
		const images: ImageContent[] = [];
		let run = i;
		for (; run < context.messages.length && context.messages[run]!.role === "toolResult"; run++) {
			const result = context.messages[run]!;
			if (result.role !== "toolResult") break;
			const text = result.content
				.filter((part): part is TextContent => part.type === "text")
				.map((part) => part.text)
				.join("\n");
			const hasImage = result.content.some((part) => part.type === "image");
			if (hasImage) images.push(...result.content.filter((part): part is ImageContent => part.type === "image"));
			out.push({
				role: "tool",
				tool_call_id: wireToolCallId(result.toolCallId),
				content: text || (hasImage ? "(see attached image)" : "(no output)"),
			});
		}
		i = run - 1;
		if (images.length > 0) {
			const parts: ChatContentPart[] = acceptsImages
				? [{ type: "text", text: "Attached image(s) from tool result:" }, ...images.map(imagePart)]
				: [{ type: "text", text: IMAGE_PLACEHOLDER }];
			out.push({ role: "user", content: parts });
		}
	}
	return out;
}

export function buildOpenAIChatParams(
	model: Model,
	context: Context,
	options: OpenAIChatOptions = {},
): ChatCompletionCreateParamsStreaming {
	const params: ChatCompletionCreateParamsStreaming = {
		model: model.id,
		messages: convertOpenAIMessages(model, context),
		stream: true,
		stream_options: { include_usage: true },
	};
	const hosted = model.provider === "openai";
	const maxTokens = options.maxTokens ?? model.maxTokens;
	if (hosted) params.max_completion_tokens = maxTokens;
	else params.max_tokens = maxTokens;
	if (hosted) params.store = false;
	if (context.tools?.length) {
		params.tools = context.tools.map((tool) => ({
			type: "function",
			function: {
				name: tool.name,
				description: tool.description,
				// Round-trip drops TypeBox's symbol-keyed metadata, leaving plain JSON Schema.
				parameters: JSON.parse(JSON.stringify(tool.parameters)) as Record<string, unknown>,
				// Local servers ignore or reject `strict`; only the hosted API implements it.
				...(hosted && tool.strict ? { strict: true } : {}),
			},
		}));
	}
	if (model.reasoning) {
		if (options.reasoningEffort) params.reasoning_effort = options.reasoningEffort;
	} else if (options.temperature !== undefined) {
		// Reasoning models reject any temperature but the default.
		params.temperature = options.temperature;
	}
	return params;
}

function buildHeaders(apiKey: string | undefined, extra?: Record<string, string>): Record<string, string> {
	const base: Record<string, string> = { "content-type": "application/json", accept: "text/event-stream" };
	if (apiKey) base.authorization = `Bearer ${apiKey}`;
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
			const error = (body as { error?: { type?: string; message?: string } | string }).error;
			if (typeof error === "string") return `${response.status} error: ${error}`;
			if (error?.message) return `${response.status} ${error.type ?? "error"}: ${error.message}`;
		}
	} catch {}
	return `${response.status} ${response.statusText || "HTTP error"}${raw ? `: ${raw.slice(0, 500)}` : ""}`;
}

function applyUsage(model: Model, draft: AssistantMessage, usage: ChatCompletionUsage): void {
	// `prompt_tokens` includes cached tokens; ezc bills them separately.
	const cached = usage.prompt_tokens_details?.cached_tokens ?? 0;
	const target = draft.usage;
	if (usage.prompt_tokens != null) target.input = Math.max(0, usage.prompt_tokens - cached);
	target.cacheRead = cached;
	if (usage.completion_tokens != null) target.output = usage.completion_tokens;
	target.totalTokens = target.input + target.output + target.cacheRead + target.cacheWrite;
	calculateCost(model, target);
}

interface StreamingToolCall extends ToolCall {
	partialJson: string;
}

interface ToolSlot {
	call: StreamingToolCall;
	contentIndex: number;
}

function withoutAccumulator(call: StreamingToolCall): ToolCall {
	const { partialJson: _drop, ...rest } = call;
	return rest;
}

/** Parse accumulated argument JSON; unparseable text becomes the sentinel `validateToolArguments` reports. */
function finalArguments(partialJson: string): Record<string, unknown> {
	const text = partialJson.trim();
	if (text === "") return {};
	try {
		const value = JSON.parse(text) as unknown;
		if (value !== null && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
		return { __parseError: "Tool call arguments must be a JSON object", __rawJson: partialJson };
	} catch (error) {
		return { __parseError: (error as Error).message, __rawJson: partialJson };
	}
}

/** Translate one response's SSE chunks into ezc events on `stream`. */
async function consumeStream(
	model: Model,
	body: ReadableStream<Uint8Array>,
	draft: AssistantMessage,
	stream: AssistantMessageEventStreamImpl,
	startedAt: number,
	signal: AbortSignal | undefined,
): Promise<void> {
	let open: { kind: "text" | "thinking"; contentIndex: number } | undefined;
	const slots: ToolSlot[] = [];
	const slotByIndex = new Map<number, ToolSlot>();
	let finishReason: string | undefined;
	let sawDone = false;

	const closeOpen = () => {
		if (!open) return;
		const part = draft.content[open.contentIndex];
		if (part?.type === "text") {
			stream.push({ type: "text_end", contentIndex: open.contentIndex, content: part.text, partial: draft });
		} else if (part?.type === "thinking") {
			stream.push({ type: "thinking_end", contentIndex: open.contentIndex, content: part.thinking, partial: draft });
		}
		open = undefined;
	};

	const appendChannel = (kind: "text" | "thinking", delta: string) => {
		draft.ttft ??= Date.now() - startedAt;
		if (open?.kind !== kind) {
			closeOpen();
			const contentIndex = draft.content.length;
			if (kind === "text") {
				draft.content.push({ type: "text", text: "" });
				stream.push({ type: "text_start", contentIndex, partial: draft });
			} else {
				draft.content.push({ type: "thinking", thinking: "" });
				stream.push({ type: "thinking_start", contentIndex, partial: draft });
			}
			open = { kind, contentIndex };
		}
		const part = draft.content[open.contentIndex]!;
		if (part.type === "text") part.text += delta;
		else if (part.type === "thinking") part.thinking += delta;
		stream.push({
			type: kind === "text" ? "text_delta" : "thinking_delta",
			contentIndex: open.contentIndex,
			delta,
			partial: draft,
		});
	};

	const findSlot = (index: number | undefined, id: string | null | undefined): ToolSlot | undefined => {
		let slot = index === undefined ? undefined : slotByIndex.get(index);
		if (!slot && id) slot = slots.find((candidate) => candidate.call.id === id);
		// Argument-only continuation without an index continues the newest call.
		if (!slot && index === undefined && !id) slot = slots.at(-1);
		// Some servers reuse index 0 for every call; a different id marks a new call.
		if (slot && id && slot.call.id && slot.call.id !== id) return undefined;
		return slot;
	};

	const applyToolDelta = (delta: NonNullable<NonNullable<ChatCompletionChunk["choices"]>[number]["delta"]>["tool_calls"]) => {
		for (const piece of delta ?? []) {
			draft.ttft ??= Date.now() - startedAt;
			let slot = findSlot(piece.index, piece.id);
			if (!slot) {
				closeOpen();
				const call: StreamingToolCall = {
					type: "toolCall",
					id: piece.id ?? "",
					name: "",
					arguments: {},
					partialJson: "",
				};
				slot = { call, contentIndex: draft.content.length };
				draft.content.push(call);
				slots.push(slot);
				if (piece.index !== undefined) slotByIndex.set(piece.index, slot);
				stream.push({ type: "toolcall_start", contentIndex: slot.contentIndex, partial: draft });
			}
			if (piece.id && !slot.call.id) slot.call.id = piece.id;
			if (piece.function?.name) slot.call.name += piece.function.name;
			const args = piece.function?.arguments;
			if (typeof args === "string" && args !== "") {
				slot.call.partialJson += args;
				stream.push({ type: "toolcall_delta", contentIndex: slot.contentIndex, delta: args, partial: draft });
			}
		}
	};

	for await (const sse of readServerSentEvents(body, signal)) {
		if (sse.data.trim() === "[DONE]") {
			sawDone = true;
			break;
		}
		let chunk: ChatCompletionChunk | null;
		try {
			chunk = JSON.parse(sse.data) as ChatCompletionChunk | null;
		} catch {
			// A container-shaped frame cut off by the stream ending is a truncated tail, not corruption
			// (omp readSseFrames); the missing finish_reason check below still decides success.
			if (sse.trailing && /^[{[]/.test(sse.data.trimStart())) break;
			// Gateways that already committed to HTTP 200 answer throttles as plain text (omp decodeStream).
			if (IN_BAND_RETRYABLE_TEXT.test(sse.data)) throw new RetryableStreamError(sse.data.trim().slice(0, 200));
			throw new Error(`Malformed SSE chunk from provider: ${sse.data.slice(0, 200)}`);
		}
		// A JSON scalar or array (double-encoded proxy page, `null`) is not an event; omp's loop skips it too.
		if (!chunk || typeof chunk !== "object" || Array.isArray(chunk)) continue;
		if (chunk.error) {
			const kind = String(chunk.error.type ?? chunk.error.code ?? "error");
			const message = `${kind}: ${chunk.error.message ?? "stream error"}`;
			if (Object.hasOwn(RETRYABLE_STREAM_ERRORS, kind)) throw new RetryableStreamError(message);
			throw new Error(message);
		}
		if (chunk.usage) applyUsage(model, draft, chunk.usage);
		const choice = Array.isArray(chunk.choices) ? chunk.choices[0] : undefined;
		if (!choice) continue;
		const delta = choice.delta;
		if (delta) {
			const reasoning = delta.reasoning_content || delta.reasoning;
			if (reasoning) appendChannel("thinking", reasoning);
			if (delta.content) appendChannel("text", delta.content);
			if (delta.tool_calls?.length) applyToolDelta(delta.tool_calls);
		}
		if (choice.finish_reason) finishReason = choice.finish_reason;
	}

	if (finishReason === undefined && !sawDone) {
		throw new Error("OpenAI-compatible stream ended before a finish_reason or [DONE]");
	}
	closeOpen();
	for (const slot of slots) {
		const call = slot.call;
		if (!call.id) call.id = `call_${startedAt.toString(36)}_${slot.contentIndex}`;
		call.arguments = finalArguments(call.partialJson);
		const finished = withoutAccumulator(call);
		draft.content[slot.contentIndex] = finished;
		stream.push({ type: "toolcall_end", contentIndex: slot.contentIndex, toolCall: finished, partial: draft });
	}
	const mapped = mapFinishReason(finishReason ?? "stop");
	// Some servers report `stop` while still emitting structured tool calls.
	draft.stopReason = mapped.stopReason === "stop" && slots.length > 0 ? "toolUse" : mapped.stopReason;
	if (draft.stopReason === "error") throw new Error(mapped.errorMessage ?? "Provider reported an error finish_reason");
}

export function streamOpenAIChat(
	model: Model,
	context: Context,
	options: OpenAIChatOptions = {},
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
			if (!apiKey && !isKeylessProvider(model.provider)) {
				const envName = getEnvApiKeyName(model.provider);
				throw new Error(
					`No API key for provider "${model.provider}"; ` +
						`${envName ? `set ${envName} or ` : ""}run: ezc login ${model.provider}`,
				);
			}
			const params = buildOpenAIChatParams(model, context, options);
			const fetchFn = options.fetch ?? fetch;
			const maxRetries = Math.max(0, options.maxRetries ?? DEFAULT_MAX_RETRIES);
			const delayCap = options.maxRetryDelayMs ?? 60_000;
			const endpoint = `${model.baseUrl.replace(/\/+$/, "")}/chat/completions`;
			const init: RequestInit = {
				method: "POST",
				headers: buildHeaders(apiKey || undefined, options.headers),
				body: JSON.stringify(params),
				signal,
			};
			for (let attempt = 0; ; attempt++) {
				if (signal?.aborted) throw signal.reason ?? new Error("Request was aborted");
				let response: Response;
				try {
					response = await fetchFn(endpoint, init);
				} catch (error) {
					if (signal?.aborted) throw error;
					throw new Error(
						`Request to ${model.baseUrl} failed: ${error instanceof Error ? error.message : String(error)}`,
					);
				}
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
					// Retry transient in-band errors only while nothing has been shown yet.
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
			draft.content = draft.content.map((part) =>
				part.type === "toolCall" && "partialJson" in part ? withoutAccumulator(part as StreamingToolCall) : part,
			);
			draft.duration = Date.now() - startedAt;
			stream.push({ type: "error", reason: draft.stopReason, error: draft });
		}
	};
	void run();
	return stream;
}

/** `streamSimple` entry: maps `reasoning` effort onto `reasoning_effort` (xhigh clamps to high). */
export function streamSimpleOpenAIChat(
	model: Model,
	context: Context,
	options: SimpleStreamOptions = {},
): AssistantMessageEventStream {
	const { reasoning, ...rest } = options;
	const effort: ReasoningEffort | undefined =
		reasoning === "xhigh"
			? "high"
			: reasoning === "minimal" || reasoning === "low" || reasoning === "medium" || reasoning === "high"
				? reasoning
				: undefined;
	return streamOpenAIChat(model, context, { ...(rest as OpenAIChatOptions), reasoningEffort: effort });
}
