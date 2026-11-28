/**
 * Scripted fake stream for ezc-core tests (no network).
 * Mirrors omp createMockModel response scripting, rewritten for @ezcross types.
 */

import {
	type AssistantMessage,
	AssistantMessageEventStreamImpl,
	type Context,
	emptyUsage,
	type Model,
	type SimpleStreamOptions,
	type StopReason,
	type TextContent,
	type ThinkingContent,
	type ToolCall,
} from "@ezcross/ezc-ai";
import type { StreamFn } from "@ezcross/ezc-core";

export type MockContent =
	| string
	| { type: "text"; text: string }
	| { type: "thinking"; thinking: string }
	| {
			type: "toolCall";
			id?: string;
			name: string;
			arguments: Record<string, unknown>;
			/** When true, emit start/delta but never toolcall_end (incomplete). */
			incomplete?: boolean;
	  };

export interface MockResponse {
	content?: ReadonlyArray<MockContent>;
	stopReason?: StopReason;
	stopDetails?: { type: string; [key: string]: unknown } | null;
	errorMessage?: string;
	/** If set, no events are emitted and result() hangs until abort/or never settles. */
	hang?: boolean;
	/** Emit start then hang (no done/error). */
	trailingNoDone?: boolean;
	throw?: string | Error;
	delayMs?: number;
}

export type MockHandler =
	| MockResponse
	| ((context: Context, options?: SimpleStreamOptions) => MockResponse | Promise<MockResponse>);

export interface MockCall {
	context: Context;
	options?: SimpleStreamOptions;
}

export interface MockModelHandle {
	model: Model;
	calls: MockCall[];
	stream: StreamFn;
	push(response: MockHandler): void;
}

function normalizeContent(
	content: ReadonlyArray<MockContent> | undefined,
	toolCallCounter: { n: number },
): Array<TextContent | ThinkingContent | ToolCall & { incomplete?: boolean }> {
	const out: Array<TextContent | ThinkingContent | ToolCall & { incomplete?: boolean }> = [];
	for (const block of content ?? []) {
		if (typeof block === "string") {
			out.push({ type: "text", text: block });
			continue;
		}
		if (block.type === "text" || block.type === "thinking") {
			out.push(block);
			continue;
		}
		toolCallCounter.n += 1;
		out.push({
			type: "toolCall",
			id: block.id ?? `tool-${toolCallCounter.n}`,
			name: block.name,
			arguments: block.arguments,
			incomplete: block.incomplete,
		});
	}
	return out;
}

export function createMockModel(options: {
	id?: string;
	responses?: MockHandler[];
	handler?: MockHandler;
} = {}): MockModelHandle {
	const model: Model = {
		id: options.id ?? "mock-model",
		name: options.id ?? "mock-model",
		api: "mock",
		provider: "mock",
		baseUrl: "mock://",
		reasoning: false,
		input: ["text"],
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow: 200_000,
		maxTokens: 32_768,
	};

	const queue = [...(options.responses ?? [])];
	const calls: MockCall[] = [];
	const toolCallCounter = { n: 0 };

	const stream: StreamFn = (_model, context, streamOptions) => {
		calls.push({ context, options: streamOptions });
		const eventStream = new AssistantMessageEventStreamImpl();

		void (async () => {
			try {
				const next = queue.length > 0 ? queue.shift()! : options.handler;
				if (!next) {
					eventStream.fail(new Error("No mock response configured"));
					return;
				}
				const response = typeof next === "function" ? await next(context, streamOptions) : next;

				if (response.delayMs && response.delayMs > 0) {
					await new Promise<void>((resolve, reject) => {
						const t = setTimeout(resolve, response.delayMs);
						streamOptions?.signal?.addEventListener(
							"abort",
							() => {
								clearTimeout(t);
								reject(new Error("aborted"));
							},
							{ once: true },
						);
					}).catch(() => {
						const msg: AssistantMessage = {
							role: "assistant",
							content: [],
							api: model.api,
							provider: model.provider,
							model: model.id,
							usage: emptyUsage(),
							stopReason: "aborted",
							errorMessage: "Request was aborted",
							timestamp: Date.now(),
						};
						eventStream.push({ type: "error", reason: "aborted", error: msg });
					});
					if (streamOptions?.signal?.aborted) return;
				}

				if (response.throw) {
					const err = typeof response.throw === "string" ? new Error(response.throw) : response.throw;
					eventStream.fail(err);
					return;
				}

				if (response.hang) {
					// Never emit; leave result pending.
					return;
				}

				const blocks = normalizeContent(response.content, toolCallCounter);
				const hasTools = blocks.some((b) => b.type === "toolCall" && !("incomplete" in b && b.incomplete));
				const stopReason: StopReason =
					response.stopReason ??
					(hasTools ? "toolUse" : "stop");

				const message: AssistantMessage = {
					role: "assistant",
					content: blocks.map((b) => {
						if (b.type === "toolCall") {
							const { incomplete: _i, ...rest } = b as ToolCall & { incomplete?: boolean };
							return rest;
						}
						return b;
					}),
					api: model.api,
					provider: model.provider,
					model: model.id,
					usage: emptyUsage(),
					stopReason,
					stopDetails: response.stopDetails ?? null,
					errorMessage: response.errorMessage,
					timestamp: Date.now(),
				};

				// For incomplete tool calls, leave them out of final content.
				if (blocks.some((b) => b.type === "toolCall" && (b as { incomplete?: boolean }).incomplete)) {
					message.content = blocks
						.filter((b) => !(b.type === "toolCall" && (b as { incomplete?: boolean }).incomplete))
						.map((b) => {
							if (b.type === "toolCall") {
								const { incomplete: _i, ...rest } = b as ToolCall & { incomplete?: boolean };
								return rest;
							}
							return b;
						});
				}

				let partial: AssistantMessage = {
					...message,
					content: [],
					stopReason: stopReason === "error" || stopReason === "aborted" ? stopReason : "stop",
				};
				eventStream.push({ type: "start", partial: { ...partial } });

				for (let i = 0; i < blocks.length; i++) {
					const block = blocks[i]!;
					if (block.type === "text") {
						partial = {
							...partial,
							content: [...partial.content, { type: "text", text: "" }],
						};
						eventStream.push({ type: "text_start", contentIndex: i, partial: { ...partial } });
						partial = {
							...partial,
							content: partial.content.map((c, idx) =>
								idx === partial.content.length - 1 && c.type === "text"
									? { type: "text", text: block.text }
									: c,
							),
						};
						eventStream.push({
							type: "text_delta",
							contentIndex: i,
							delta: block.text,
							partial: { ...partial },
						});
						eventStream.push({
							type: "text_end",
							contentIndex: i,
							content: block.text,
							partial: { ...partial },
						});
					} else if (block.type === "thinking") {
						partial = {
							...partial,
							content: [...partial.content, { type: "thinking", thinking: block.thinking }],
						};
						eventStream.push({ type: "thinking_start", contentIndex: i, partial: { ...partial } });
						eventStream.push({
							type: "thinking_end",
							contentIndex: i,
							content: block.thinking,
							partial: { ...partial },
						});
					} else if (block.type === "toolCall") {
						const incomplete = !!(block as { incomplete?: boolean }).incomplete;
						const tc: ToolCall = {
							type: "toolCall",
							id: block.id,
							name: block.name,
							arguments: block.arguments,
						};
						partial = {
							...partial,
							content: [...partial.content, { ...tc, arguments: {} }],
						};
						eventStream.push({ type: "toolcall_start", contentIndex: i, partial: { ...partial } });
						partial = {
							...partial,
							content: partial.content.map((c, idx) =>
								idx === partial.content.length - 1 && c.type === "toolCall" ? tc : c,
							),
						};
						eventStream.push({
							type: "toolcall_delta",
							contentIndex: i,
							delta: JSON.stringify(tc.arguments),
							partial: { ...partial },
						});
						if (!incomplete) {
							eventStream.push({
								type: "toolcall_end",
								contentIndex: i,
								toolCall: tc,
								partial: { ...partial },
							});
						}
					}
				}

				if (response.trailingNoDone) {
					// End iterator without done/error; settle result with final message.
					eventStream.end(message);
					return;
				}

				partial = { ...message };
				if (stopReason === "error" || stopReason === "aborted") {
					eventStream.push({
						type: "error",
						reason: stopReason,
						error: message,
					});
				} else {
					eventStream.push({
						type: "done",
						reason: stopReason,
						message,
					});
				}
			} catch (err) {
				eventStream.fail(err);
			}
		})();

		return eventStream;
	};

	return {
		model,
		calls,
		stream,
		push(response) {
			queue.push(response);
		},
	};
}
