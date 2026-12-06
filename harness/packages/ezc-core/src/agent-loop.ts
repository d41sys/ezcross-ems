/**
 * ezc-core agent loop.
 *
 * Design adapted from oh-my-pi (omp) packages/agent agent-loop — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-core; no omp source copied verbatim.
 *
 * Drops vs omp (not built in v1): parallel/speculative tool execution (P),
 * compaction (C), IRC/aside/harmony/dialect/soft-tool/telemetry/proxy/
 * append-only context/pause gate/yield (X).
 */

import {
	type AssistantMessage,
	type AssistantMessageEvent,
	type Context,
	emptyUsage,
	EventStream,
	type Message,
	type Model,
	type StreamFn,
	type ToolCall,
	type ToolResultMessage,
	validateToolArguments,
} from "@ezcross/ezc-ai";
import {
	MISSING_APPROVAL_HANDLER_REASON,
	resolveToolApproval,
	type ToolApprovalAuditRecord,
	type ToolApprovalRequest,
} from "./approval-policy.ts";
import type {
	AgentContext,
	AgentEvent,
	AgentLoopConfig,
	AgentMessage,
	AgentTool,
	AgentToolCall,
	AgentToolResult,
	ToolCallContext,
} from "./types.ts";

/** Abort reason: graceful post-tool stop (omp TERMINAL_TOOL_RESULT_ABORT_REASON). */
export const TERMINAL_TOOL_RESULT_ABORT_REASON = Symbol.for("ezc-core.terminal-tool-result");

export const STREAM_INTERRUPTED_AFTER_CONTENT_STOP_DETAIL = "stream_interrupted_after_content";

export type AgentEventSink = (event: AgentEvent) => Promise<void> | void;

function isHardAbort(signal: AbortSignal | undefined): boolean {
	return Boolean(signal?.aborted && signal.reason !== TERMINAL_TOOL_RESULT_ABORT_REASON);
}

async function awaitWithAbort<T>(
	work: () => Promise<T> | T,
	signal: AbortSignal | undefined,
	options?: { deferAbortToMicrotask?: boolean },
): Promise<{ aborted: true } | { aborted: false; value: T }> {
	if (isHardAbort(signal)) {
		return { aborted: true };
	}
	const workPromise = Promise.resolve(work());
	if (!signal) {
		return { aborted: false, value: await workPromise };
	}
	const wrappedPromise = workPromise.then((value) => ({ aborted: false as const, value }));
	const { promise: abortPromise, resolve: resolveAbort } = Promise.withResolvers<{ aborted: true }>();
	const onAbort = () => {
		if (!isHardAbort(signal)) return;
		if (options?.deferAbortToMicrotask) {
			queueMicrotask(() => resolveAbort({ aborted: true }));
		} else {
			resolveAbort({ aborted: true });
		}
	};
	signal.addEventListener("abort", onAbort, { once: true });
	if (isHardAbort(signal)) {
		signal.removeEventListener("abort", onAbort);
		workPromise.catch(() => {});
		wrappedPromise.catch(() => {});
		return { aborted: true };
	}
	try {
		return await Promise.race([wrappedPromise, abortPromise]);
	} finally {
		signal.removeEventListener("abort", onAbort);
		workPromise.catch(() => {});
	}
}

function recordApprovalDecision(
	config: AgentLoopConfig,
	record: ToolApprovalAuditRecord,
): void {
	if (!config.onApprovalDecision) return;
	try {
		config.onApprovalDecision(record);
	} catch {
		// Audit observer failures must never bypass approval enforcement.
	}
}

async function drainQueue(
	fn: ((signal?: AbortSignal) => Promise<AgentMessage[]>) | undefined,
	signal?: AbortSignal,
): Promise<AgentMessage[]> {
	if (!fn || isHardAbort(signal)) return [];
	return (await fn(signal)) ?? [];
}


function createAgentStream(): EventStream<AgentEvent, AgentMessage[]> {
	return new EventStream<AgentEvent, AgentMessage[]>(
		(event) => event.type === "agent_end",
		(event) => (event.type === "agent_end" ? event.messages : []),
	);
}

function defaultConvertToLlm(messages: AgentMessage[]): Message[] {
	return messages.filter(
		(m): m is Message => m.role === "user" || m.role === "assistant" || m.role === "toolResult",
	);
}

function resolveModel(config: AgentLoopConfig): Model {
	return config.getModel?.() ?? config.model;
}

/** omp abortReasonText: bare abort() → generic sentinel; string/Error reasons pass through. */
function abortReasonText(signal: AbortSignal | undefined): string {
	const reason = signal?.reason;
	if (typeof reason === "string" && reason.trim().length > 0) return reason;
	if (reason instanceof Error && reason.name !== "AbortError" && reason.message.trim().length > 0) {
		return reason.message;
	}
	return "Request was aborted";
}

function createErrorAssistant(
	model: Model,
	stopReason: "error" | "aborted",
	errorMessage: string,
): AssistantMessage {
	return {
		role: "assistant",
		content: [{ type: "text", text: "" }],
		api: model.api,
		provider: model.provider,
		model: model.id,
		usage: emptyUsage(),
		stopReason,
		errorMessage,
		timestamp: Date.now(),
	};
}

function createErrorToolResult(message: string): AgentToolResult {
	return {
		content: [{ type: "text", text: message }],
		details: {},
	};
}

function toolCallsOf(message: AssistantMessage): AgentToolCall[] {
	return message.content.filter((c): c is AgentToolCall => c.type === "toolCall");
}

function isCompleteToolCall(tc: AgentToolCall): boolean {
	return typeof tc.id === "string" && tc.id.length > 0 && typeof tc.name === "string" && tc.name.length > 0;
}

/** True when a stream error is recoverable by running already-complete tool calls. */
function isTransientStreamError(message: AssistantMessage): boolean {
	if (message.stopReason !== "error") return false;
	const text = message.errorMessage ?? "";
	return /stream_read_error|stream.?interrupt|JSON parse|envelope.?truncat/i.test(text);
}

/**
 * Trailing assistant whose runnable tool calls have no results yet.
 */
export function unpairedToolCallTail(messages: readonly AgentMessage[]): AssistantMessage | undefined {
	const tail = messages[messages.length - 1];
	if (!tail || tail.role !== "assistant") return undefined;
	if (tail.stopReason !== "toolUse" && tail.stopReason !== "stop") return undefined;
	const calls = toolCallsOf(tail);
	if (calls.length === 0) return undefined;

	const answered = new Set<string>();
	for (let i = messages.length - 2; i >= 0; i--) {
		const m = messages[i];
		if (!m || m.role !== "toolResult") break;
		answered.add(m.toolCallId);
	}
	const hasUnpaired = calls.some((c) => isCompleteToolCall(c) && !answered.has(c.id));
	return hasUnpaired ? tail : undefined;
}

export function agentLoop(
	prompts: AgentMessage[],
	context: AgentContext,
	config: AgentLoopConfig,
	signal?: AbortSignal,
	streamFn?: StreamFn,
): EventStream<AgentEvent, AgentMessage[]> {
	const stream = createAgentStream();
	void (async () => {
		try {
			const newMessages: AgentMessage[] = [...prompts];
			const currentContext: AgentContext = {
				...context,
				systemPrompt: [...context.systemPrompt],
				messages: [...context.messages, ...prompts],
				tools: context.tools ? [...context.tools] : undefined,
			};
			stream.push({ type: "agent_start" });
			await runLoop(currentContext, newMessages, config, signal, (e) => stream.push(e), streamFn, true);
		} catch (err) {
			stream.fail(err);
		}
	})();
	return stream;
}

export function agentLoopContinue(
	context: AgentContext,
	config: AgentLoopConfig,
	signal?: AbortSignal,
	streamFn?: StreamFn,
): EventStream<AgentEvent, AgentMessage[]> {
	if (context.messages.length === 0) {
		throw new Error("Cannot continue: no messages in context");
	}
	const last = context.messages[context.messages.length - 1];
	if (last?.role === "assistant" && !unpairedToolCallTail(context.messages)) {
		throw new Error("Cannot continue from message role: assistant");
	}

	const stream = createAgentStream();
	void (async () => {
		try {
			const newMessages: AgentMessage[] = [];
			const currentContext: AgentContext = {
				...context,
				systemPrompt: [...context.systemPrompt],
				messages: [...context.messages],
				tools: context.tools ? [...context.tools] : undefined,
			};
			stream.push({ type: "agent_start" });
			await runLoop(currentContext, newMessages, config, signal, (e) => stream.push(e), streamFn, false);
		} catch (err) {
			stream.fail(err);
		}
	})();
	return stream;
}

async function runLoop(
	currentContext: AgentContext,
	newMessages: AgentMessage[],
	config: AgentLoopConfig,
	signal: AbortSignal | undefined,
	emit: AgentEventSink,
	streamFn: StreamFn | undefined,
	emitPrompts: boolean,
): Promise<void> {
	if (emitPrompts) {
		for (const prompt of newMessages) {
			await emit({ type: "message_start", message: prompt });
			await emit({ type: "message_end", message: prompt });
		}
	}

	// Continue path: re-execute unpaired trailing tool calls before the next model call.
	const unpaired = unpairedToolCallTail(currentContext.messages);
	if (unpaired) {
		await emit({ type: "turn_start" });
		const batch = await executeToolCalls(currentContext, unpaired, config, signal, emit);
		for (const result of batch.messages) {
			currentContext.messages.push(result);
			newMessages.push(result);
		}
		await emitTurnEnd(currentContext, unpaired, batch.messages, config, signal, emit, {
			willContinue: !batch.terminate && !signal?.aborted,
		});
		if (batch.terminate || signal?.aborted) {
			await emit({ type: "agent_end", messages: newMessages });
			return;
		}
	}

	let pendingMessages: AgentMessage[] = await drainQueue(config.getSteeringMessages, signal);

	while (true) {
		let hasMoreToolCalls = true;

		while (hasMoreToolCalls || pendingMessages.length > 0) {
			if (signal?.aborted && signal.reason !== TERMINAL_TOOL_RESULT_ABORT_REASON) {
				const model = resolveModel(config);
				const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
				currentContext.messages.push(msg);
				newMessages.push(msg);
				await emit({ type: "message_start", message: msg });
				await emit({ type: "message_end", message: msg });
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}

			// omp: fold pending into context now; defer message events until prep succeeds or errors.
			const deferredInputs: AgentMessage[] = [];
			if (pendingMessages.length > 0) {
				for (const message of pendingMessages) {
					currentContext.messages.push(message);
					newMessages.push(message);
					deferredInputs.push(message);
				}
				pendingMessages = [];
			}

			await config.syncContextBeforeModelCall?.(currentContext, signal);

			// Build provider context + gate before turn_start (omp).
			const gate = await prepareProviderCall(currentContext, config, signal);
			if (gate.kind === "stop") {
				// omp clean stop before an open turn: flush deferred inputs only — no
				// synthetic assistant, no turn_start/turn_end.
				for (const message of deferredInputs) {
					await emit({ type: "message_start", message });
					await emit({ type: "message_end", message });
				}
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}
			if (gate.kind === "error") {
				// omp: open the turn, emit deferred inputs, then the error assistant.
				await emit({ type: "turn_start" });
				for (const message of deferredInputs) {
					await emit({ type: "message_start", message });
					await emit({ type: "message_end", message });
				}
				const msg = gate.message;
				currentContext.messages.push(msg);
				newMessages.push(msg);
				await emit({ type: "message_start", message: msg });
				await emit({ type: "message_end", message: msg });
				await emitTurnEnd(currentContext, msg, [], config, signal, emit, { willContinue: false });
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}

			await emit({ type: "turn_start" });
			for (const message of deferredInputs) {
				await emit({ type: "message_start", message });
				await emit({ type: "message_end", message });
			}

			const message = await streamAssistantResponse(
				currentContext,
				config,
				signal,
				emit,
				streamFn,
				gate.providerContext,
				gate.model,
			);
			newMessages.push(message);

			if (message.stopReason === "aborted") {
				await emitTurnEnd(currentContext, message, [], config, signal, emit, { willContinue: false });
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}

			const calls = toolCallsOf(message);
			const completeCalls = calls.filter(isCompleteToolCall);

			// Transient stream error with complete tool calls → recover like omp.
			if (message.stopReason === "error") {
				if (isTransientStreamError(message) && completeCalls.length > 0) {
					message.stopReason = "toolUse";
					message.stopDetails = { type: STREAM_INTERRUPTED_AFTER_CONTENT_STOP_DETAIL };
					delete message.errorMessage;
					const batch = await executeToolCalls(currentContext, message, config, signal, emit, completeCalls);
					for (const result of batch.messages) {
						currentContext.messages.push(result);
						newMessages.push(result);
					}
					await emitTurnEnd(currentContext, message, batch.messages, config, signal, emit, {
						willContinue: !batch.terminate && !signal?.aborted,
					});
					if (batch.terminate || signal?.aborted) {
						await emit({ type: "agent_end", messages: newMessages });
						return;
					}
					hasMoreToolCalls = !batch.terminate;
					pendingMessages = await drainQueue(config.getSteeringMessages, signal);
					continue;
				}

				// Non-recoverable error: pair complete calls with synthetic not-executed results.
				if (completeCalls.length > 0) {
					const synthetic = await pairErrorToolResults(completeCalls, message, emit);
					for (const result of synthetic) {
						currentContext.messages.push(result);
						newMessages.push(result);
					}
					await emitTurnEnd(currentContext, message, synthetic, config, signal, emit, { willContinue: false });
				} else {
					await emitTurnEnd(currentContext, message, [], config, signal, emit, { willContinue: false });
				}
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}

			const toolResults: ToolResultMessage[] = [];
			hasMoreToolCalls = false;

			if (calls.length > 0) {
				const runnable = calls.filter(isCompleteToolCall);
				const batch =
					message.stopReason === "length"
						? await failToolCallsFromTruncatedMessage(runnable, emit)
						: await executeToolCalls(currentContext, message, config, signal, emit, runnable);
				toolResults.push(...batch.messages);
				hasMoreToolCalls = !batch.terminate && message.stopReason !== "length";

				for (const result of toolResults) {
					currentContext.messages.push(result);
					newMessages.push(result);
				}
			}

			const terminalYield = signal?.aborted && signal.reason === TERMINAL_TOOL_RESULT_ABORT_REASON;
			await emitTurnEnd(currentContext, message, toolResults, config, signal, emit, {
				willContinue: hasMoreToolCalls && !terminalYield,
			});

			if (terminalYield) {
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}

			if (signal?.aborted) {
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}

			pendingMessages = await drainQueue(config.getSteeringMessages, signal);
			if (isHardAbort(signal)) {
				await emit({ type: "agent_end", messages: newMessages });
				return;
			}
		}

		const followUps = await drainQueue(config.getFollowUpMessages, signal);
		if (isHardAbort(signal)) {
			await emit({ type: "agent_end", messages: newMessages });
			return;
		}
		if (followUps.length > 0) {
			pendingMessages = followUps;
			continue;
		}
		break;
	}

	await emit({ type: "agent_end", messages: newMessages });
}

async function emitTurnEnd(
	currentContext: AgentContext,
	message: AgentMessage,
	toolResults: ToolResultMessage[],
	config: AgentLoopConfig,
	signal: AbortSignal | undefined,
	emit: AgentEventSink,
	context: { willContinue?: boolean },
): Promise<void> {
	await emit({ type: "turn_end", message, toolResults });
	const terminalYield = signal?.reason === TERMINAL_TOOL_RESULT_ABORT_REASON;
	const isAbortedOrError =
		message.role === "assistant" && (message.stopReason === "aborted" || message.stopReason === "error");
	if ((signal?.aborted && !terminalYield) || isAbortedOrError) {
		// Skip onTurnEnd for hard abort/error (omp semantics), except terminal yield.
		if (!terminalYield) return;
	}
	await config.onTurnEnd?.(currentContext.messages, terminalYield ? undefined : signal, {
		message,
		toolResults,
		additionalMessages: [],
		willContinue: context.willContinue ?? false,
	});
}

type ProviderPrep =
	| { kind: "ok"; providerContext: Context; model: Model }
	| { kind: "stop"; message: AssistantMessage }
	| { kind: "error"; message: AssistantMessage };

async function prepareProviderCall(
	context: AgentContext,
	config: AgentLoopConfig,
	signal: AbortSignal | undefined,
): Promise<ProviderPrep> {
	const model = resolveModel(config);
	if (signal?.aborted) {
		return { kind: "stop", message: createErrorAssistant(model, "aborted", abortReasonText(signal)) };
	}

	let agentMessages = context.messages;
	if (config.transformContext) {
		try {
			agentMessages = await config.transformContext(agentMessages, signal);
		} catch (err) {
			return {
				kind: "error",
				message: createErrorAssistant(
					model,
					signal?.aborted ? "aborted" : "error",
					err instanceof Error ? err.message : String(err),
				),
			};
		}
	}

	const convert = config.convertToLlm ?? defaultConvertToLlm;
	let llmMessages: Message[];
	try {
		llmMessages = await convert(agentMessages);
	} catch (err) {
		return {
			kind: "error",
			message: createErrorAssistant(model, "error", err instanceof Error ? err.message : String(err)),
		};
	}

	let providerContext: Context = {
		systemPrompt: context.systemPrompt,
		messages: llmMessages,
		tools: context.tools,
	};
	if (config.transformProviderContext) {
		try {
			providerContext = await config.transformProviderContext(providerContext, model);
		} catch (err) {
			return {
				kind: "error",
				message: createErrorAssistant(
					model,
					signal?.aborted ? "aborted" : "error",
					err instanceof Error ? err.message : String(err),
				),
			};
		}
	}

	if (isHardAbort(signal)) {
		return { kind: "stop", message: createErrorAssistant(model, "aborted", abortReasonText(signal)) };
	}

	if (config.beforeModelCall) {
		try {
			const gate = await config.beforeModelCall(providerContext, signal);
			if (isHardAbort(signal)) {
				return { kind: "stop", message: createErrorAssistant(model, "aborted", abortReasonText(signal)) };
			}
			if (gate && gate.stop) {
				return {
					kind: "stop",
					message: createErrorAssistant(model, "aborted", gate.reason ?? "Stopped before model call"),
				};
			}
		} catch (err) {
			return {
				kind: "error",
				message: createErrorAssistant(
					model,
					signal?.aborted ? "aborted" : "error",
					err instanceof Error ? err.message : String(err),
				),
			};
		}
	}

	return { kind: "ok", providerContext, model };
}


async function nextStreamEvent<T>(
	iterator: AsyncIterator<T>,
	signal?: AbortSignal,
): Promise<IteratorResult<T> | { aborted: true }> {
	if (signal?.aborted) return { aborted: true };
	const nextPromise = iterator.next();
	if (!signal) return nextPromise;
	const { promise: abortPromise, resolve: resolveAbort } = Promise.withResolvers<{ aborted: true }>();
	const onAbort = () => resolveAbort({ aborted: true });
	signal.addEventListener("abort", onAbort, { once: true });
	try {
		return await Promise.race([nextPromise, abortPromise]);
	} finally {
		signal.removeEventListener("abort", onAbort);
		nextPromise.catch(() => {});
	}
}

async function streamAssistantResponse(
	context: AgentContext,
	config: AgentLoopConfig,
	signal: AbortSignal | undefined,
	emit: AgentEventSink,
	streamFunction: StreamFn | undefined,
	providerContext: Context,
	model: Model,
): Promise<AssistantMessage> {
	if (signal?.aborted) {
		const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
		await emit({ type: "message_start", message: msg });
		await emit({ type: "message_end", message: msg });
		context.messages.push(msg);
		return msg;
	}

	if (!streamFunction) {
		const msg = createErrorAssistant(model, "error", "No stream function configured");
		await emit({ type: "message_start", message: msg });
		await emit({ type: "message_end", message: msg });
		context.messages.push(msg);
		return msg;
	}

	let resolvedApiKey: string | undefined;
	if (config.getApiKey) {
		try {
			const keyOutcome = await awaitWithAbort(() => config.getApiKey!(model), signal);
			if (keyOutcome.aborted || isHardAbort(signal)) {
				const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
				await emit({ type: "message_start", message: msg });
				await emit({ type: "message_end", message: msg });
				context.messages.push(msg);
				return msg;
			}
			resolvedApiKey = keyOutcome.value;
		} catch (err) {
			const msg = createErrorAssistant(
				model,
				signal?.aborted ? "aborted" : "error",
				signal?.aborted ? abortReasonText(signal) : err instanceof Error ? err.message : String(err),
			);
			await emit({ type: "message_start", message: msg });
			await emit({ type: "message_end", message: msg });
			context.messages.push(msg);
			return msg;
		}
	}

	let response;
	try {
		const streamOutcome = await awaitWithAbort(
			() =>
				streamFunction(model, providerContext, {
					...config,
					apiKey: typeof resolvedApiKey === "string" ? resolvedApiKey : undefined,
					signal,
					sessionId: config.sessionId,
				}),
			signal,
		);
		if (streamOutcome.aborted || isHardAbort(signal)) {
			const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
			await emit({ type: "message_start", message: msg });
			await emit({ type: "message_end", message: msg });
			context.messages.push(msg);
			return msg;
		}
		response = streamOutcome.value;
	} catch (err) {
		if (signal?.aborted) {
			const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
			await emit({ type: "message_start", message: msg });
			await emit({ type: "message_end", message: msg });
			context.messages.push(msg);
			return msg;
		}
		const msg = createErrorAssistant(model, "error", err instanceof Error ? err.message : String(err));
		await emit({ type: "message_start", message: msg });
		await emit({ type: "message_end", message: msg });
		context.messages.push(msg);
		return msg;
	}

	let partialMessage: AssistantMessage | null = null;
	let addedPartial = false;
	let sawTerminal = false;

	const consumeAbort = () => {
		if (!signal) return;
		// Listen once so abort during stall resolves quickly without awaiting iterator return.
	};
	consumeAbort();

	const iterator = response[Symbol.asyncIterator]();
	try {
		while (true) {
			const stepped = await nextStreamEvent(iterator, signal);
			if ("aborted" in stepped && stepped.aborted) {
				const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
				if (partialMessage) {
					msg.content = finalizePartialContent(partialMessage);
					msg.usage = partialMessage.usage;
				}
				if (addedPartial) {
					context.messages[context.messages.length - 1] = msg;
				} else {
					context.messages.push(msg);
					await emit({ type: "message_start", message: { ...msg } });
				}
				await emit({ type: "message_end", message: msg });
				return msg;
			}
			const iterResult = stepped as IteratorResult<AssistantMessageEvent>;
			if (iterResult.done) break;
			const event = iterResult.value;

			switch (event.type) {
				case "start":
					partialMessage = event.partial;
					context.messages.push(partialMessage);
					addedPartial = true;
					await emit({ type: "message_start", message: { ...partialMessage } });
					break;
				case "text_start":
				case "text_delta":
				case "text_end":
				case "thinking_start":
				case "thinking_delta":
				case "thinking_end":
				case "toolcall_start":
				case "toolcall_delta":
				case "toolcall_end":
					if (partialMessage) {
						partialMessage = event.partial;
						context.messages[context.messages.length - 1] = partialMessage;
						await emit({
							type: "message_update",
							assistantMessageEvent: event,
							message: { ...partialMessage },
						});
					}
					break;
				case "done":
				case "error": {
					sawTerminal = true;
					const finalMessage =
						event.type === "done"
							? event.message
							: event.error;
					if (addedPartial) {
						context.messages[context.messages.length - 1] = finalMessage;
					} else {
						context.messages.push(finalMessage);
						await emit({ type: "message_start", message: { ...finalMessage } });
					}
					await emit({ type: "message_end", message: finalMessage });
					return finalMessage;
				}
			}
		}
	} catch (err) {
		if (signal?.aborted) {
			const msg = createErrorAssistant(model, "aborted", abortReasonText(signal));
			if (addedPartial && partialMessage) {
				msg.content = finalizePartialContent(partialMessage);
				context.messages[context.messages.length - 1] = msg;
			} else {
				context.messages.push(msg);
				await emit({ type: "message_start", message: msg });
			}
			await emit({ type: "message_end", message: msg });
			return msg;
		}
		const msg = createErrorAssistant(model, "error", err instanceof Error ? err.message : String(err));
		if (addedPartial) {
			context.messages[context.messages.length - 1] = msg;
		} else {
			context.messages.push(msg);
			await emit({ type: "message_start", message: msg });
		}
		await emit({ type: "message_end", message: msg });
		return msg;
	}

	// Trailing finalization without done/error (#12543).
	if (!sawTerminal) {
		let finalMessage: AssistantMessage;
		try {
			const resultOutcome = await awaitWithAbort(() => response.result(), signal);
			if (resultOutcome.aborted) {
				finalMessage = createErrorAssistant(model, "aborted", abortReasonText(signal));
				if (partialMessage) {
					finalMessage.content = finalizePartialContent(partialMessage);
					finalMessage.usage = partialMessage.usage;
				}
			} else {
				finalMessage = resultOutcome.value;
			}
		} catch {
			finalMessage =
				partialMessage ??
				createErrorAssistant(model, signal?.aborted ? "aborted" : "error", abortReasonText(signal));
			if (!partialMessage) {
				finalMessage = createErrorAssistant(model, "error", "Stream ended without a final result");
			} else {
				finalMessage = {
					...partialMessage,
					stopReason: partialMessage.stopReason === "toolUse" ? "toolUse" : partialMessage.stopReason || "stop",
				};
			}
		}

		// Drop incomplete tool calls that never got toolcall_end.
		if (partialMessage) {
			finalMessage = {
				...finalMessage,
				content: finalizePartialContent(finalMessage),
			};
		}

		if (addedPartial) {
			context.messages[context.messages.length - 1] = finalMessage;
		} else {
			context.messages.push(finalMessage);
			await emit({ type: "message_start", message: { ...finalMessage } });
		}
		await emit({ type: "message_end", message: finalMessage });
		return finalMessage;
	}

	// Unreachable safety.
	const fallback = createErrorAssistant(model, "error", "Stream ended without a final result");
	context.messages.push(fallback);
	await emit({ type: "message_start", message: fallback });
	await emit({ type: "message_end", message: fallback });
	return fallback;
}

function finalizePartialContent(message: AssistantMessage): AssistantMessage["content"] {
	// Keep only blocks that are complete enough. Incomplete tool calls (still
	// streaming args without toolcall_end) are dropped by the mock/stream layer
	// when content is finalized; here we keep all toolCall blocks that have id+name.
	return message.content.filter((block) => {
		if (block.type !== "toolCall") return true;
		return isCompleteToolCall(block);
	});
}

async function failToolCallsFromTruncatedMessage(
	toolCalls: AgentToolCall[],
	emit: AgentEventSink,
): Promise<{ messages: ToolResultMessage[]; terminate: boolean }> {
	const messages: ToolResultMessage[] = [];
	for (const toolCall of toolCalls) {
		await emit({
			type: "tool_execution_start",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			args: toolCall.arguments,
		});
		const result = createErrorToolResult(
			`Tool call "${toolCall.name}" was not executed: the response hit the output token limit, so its arguments may be truncated. Re-issue the tool call with complete arguments. Split large writes into smaller chunks.`,
		);
		await emit({
			type: "tool_execution_end",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			result,
			isError: true,
		});
		const toolResultMessage: ToolResultMessage = {
			role: "toolResult",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			content: result.content,
			details: result.details,
			isError: true,
			timestamp: Date.now(),
		};
		await emit({ type: "message_start", message: toolResultMessage });
		await emit({ type: "message_end", message: toolResultMessage });
		messages.push(toolResultMessage);
	}
	return { messages, terminate: false };
}

async function pairErrorToolResults(
	toolCalls: AgentToolCall[],
	assistant: AssistantMessage,
	emit: AgentEventSink,
): Promise<ToolResultMessage[]> {
	const messages: ToolResultMessage[] = [];
	const upstream = assistant.errorMessage ?? "provider error";
	for (const toolCall of toolCalls) {
		await emit({
			type: "tool_execution_start",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			args: toolCall.arguments,
		});
		const result = createErrorToolResult(
			`Tool call "${toolCall.name}" was not executed because the assistant turn ended with a provider error: ${upstream}`,
		);
		await emit({
			type: "tool_execution_end",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			result,
			isError: true,
		});
		const toolResultMessage: ToolResultMessage = {
			role: "toolResult",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			content: result.content,
			details: { notExecuted: true, upstreamError: upstream },
			isError: true,
			timestamp: Date.now(),
		};
		await emit({ type: "message_start", message: toolResultMessage });
		await emit({ type: "message_end", message: toolResultMessage });
		messages.push(toolResultMessage);
	}
	return messages;
}

async function executeToolCalls(
	currentContext: AgentContext,
	assistantMessage: AssistantMessage,
	config: AgentLoopConfig,
	signal: AbortSignal | undefined,
	emit: AgentEventSink,
	toolCalls: AgentToolCall[] = toolCallsOf(assistantMessage).filter(isCompleteToolCall),
): Promise<{ messages: ToolResultMessage[]; terminate: boolean }> {
	const messages: ToolResultMessage[] = [];
	let terminate = false;
	const total = toolCalls.length;

	for (let index = 0; index < toolCalls.length; index++) {
		const toolCall = toolCalls[index]!;
		if (isHardAbort(signal)) {
			// Tool calls remaining after an abort must NEVER execute, but emit paired
			// aborted tool results so the transcript remains balanced for future turns.
			terminate = true;
			const reason = abortReasonText(signal);
			const result: AgentToolResult = {
				content: [{ type: "text", text: `Tool call "${toolCall.name}" was not executed: ${reason}` }],
				details: { aborted: true, notExecuted: true },
			};
			await emit({
				type: "tool_execution_start",
				toolCallId: toolCall.id,
				toolName: toolCall.name,
				args: toolCall.arguments,
			});
			await emit({
				type: "tool_execution_end",
				toolCallId: toolCall.id,
				toolName: toolCall.name,
				result,
				isError: true,
			});
			const toolResultMessage: ToolResultMessage = {
				role: "toolResult",
				toolCallId: toolCall.id,
				toolName: toolCall.name,
				content: result.content,
				details: result.details,
				isError: true,
				timestamp: Date.now(),
			};
			await emit({ type: "message_start", message: toolResultMessage });
			await emit({ type: "message_end", message: toolResultMessage });
			messages.push(toolResultMessage);
			continue;
		}
		const batchCtx: ToolCallContext = {
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			index,
			total,
		};

		const prepared = await prepareToolCall(currentContext, assistantMessage, toolCall, config, signal);

		const startArgs =
			prepared.kind === "prepared" || prepared.kind === "blocked" || prepared.kind === "aborted"
				? prepared.args
				: toolCall.arguments;

		await emit({
			type: "tool_execution_start",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			args: startArgs,
		});

		let finalized: { result: AgentToolResult; isError: boolean };

		if (prepared.kind === "immediate") {
			finalized = { result: prepared.result, isError: prepared.isError };
		} else if (prepared.kind === "blocked") {
			finalized = { result: prepared.result, isError: true };
		} else if (prepared.kind === "aborted") {
			finalized = { result: prepared.result, isError: true };
			terminate = true;
		} else {
			const executed = await executePrepared(prepared, signal, emit, batchCtx);
			finalized = { result: executed.result, isError: executed.isError };
			if (executed.aborted || isHardAbort(signal)) {
				terminate = true;
			}
			if (config.afterToolCall && !executed.aborted) {
				try {
					const after = await config.afterToolCall(
						{
							assistantMessage,
							toolCall: prepared.toolCall,
							args: prepared.args,
							result: finalized.result,
							isError: finalized.isError,
							context: currentContext,
						},
						signal,
					);
					if (after) {
						finalized = {
							result: {
								...finalized.result,
								content: after.content ?? finalized.result.content,
								details: after.details ?? finalized.result.details,
							},
							isError: after.isError ?? finalized.isError,
						};
					}
				} catch (err) {
					finalized = {
						result: createErrorToolResult(err instanceof Error ? err.message : String(err)),
						isError: true,
					};
				}
			}
		}

		await emit({
			type: "tool_execution_end",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			result: finalized.result,
			isError: finalized.isError,
		});

		const toolResultMessage: ToolResultMessage = {
			role: "toolResult",
			toolCallId: toolCall.id,
			toolName: toolCall.name,
			content: finalized.result.content ?? [],
			details: finalized.result.details,
			isError: finalized.isError,
			timestamp: Date.now(),
		};
		await emit({ type: "message_start", message: toolResultMessage });
		await emit({ type: "message_end", message: toolResultMessage });
		messages.push(toolResultMessage);

		if (signal?.aborted && signal.reason === TERMINAL_TOOL_RESULT_ABORT_REASON) {
			terminate = true;
			break;
		}
	}

	return { messages, terminate };
}

type Prepared =
	| { kind: "prepared"; toolCall: AgentToolCall; tool: AgentTool; args: Record<string, unknown> }
	| { kind: "immediate"; result: AgentToolResult; isError: boolean }
	| { kind: "blocked"; result: AgentToolResult; args: Record<string, unknown> }
	| { kind: "aborted"; result: AgentToolResult; args: Record<string, unknown> };

async function prepareToolCall(
	currentContext: AgentContext,
	assistantMessage: AssistantMessage,
	toolCall: AgentToolCall,
	config: AgentLoopConfig,
	signal: AbortSignal | undefined,
): Promise<Prepared> {
	if (isHardAbort(signal)) {
		return {
			kind: "aborted",
			result: createErrorToolResult(`Tool call "${toolCall.name}" was not executed: ${abortReasonText(signal)}`),
			args: toolCall.arguments,
		};
	}

	const tools = currentContext.tools ?? [];
	const tool = tools.find((t) => t.name === toolCall.name);
	if (!tool) {
		return {
			kind: "immediate",
			result: createErrorToolResult(`Tool ${toolCall.name} not found`),
			isError: true,
		};
	}

	try {
		let argsSource: ToolCall = toolCall;
		if (config.transformToolCallArguments) {
			argsSource = {
				...toolCall,
				arguments: config.transformToolCallArguments({ ...toolCall.arguments }, toolCall.name),
			};
		}
		let validatedArgs = validateToolArguments(tool, argsSource) as Record<string, unknown>;

		if (config.beforeToolCall) {
			const beforeOutcome = await awaitWithAbort(
				() =>
					config.beforeToolCall!(
						{
							assistantMessage,
							toolCall,
							args: validatedArgs,
							tool,
							context: currentContext,
						},
						signal,
					),
				signal,
			);

			if (beforeOutcome.aborted || isHardAbort(signal)) {
				return {
					kind: "aborted",
					result: createErrorToolResult(`Operation aborted: ${abortReasonText(signal)}`),
					args: validatedArgs,
				};
			}

			const beforeResult = beforeOutcome.value;

			if (beforeResult?.block) {
				return {
					kind: "blocked",
					result: createErrorToolResult(beforeResult.reason || "Tool execution was blocked"),
					args: validatedArgs,
				};
			}

			if (beforeResult?.args) {
				// Revalidate replacement against schema.
				try {
					validatedArgs = validateToolArguments(tool, {
						...toolCall,
						arguments: beforeResult.args,
					}) as Record<string, unknown>;
				} catch (err) {
					return {
						kind: "immediate",
						result: createErrorToolResult(err instanceof Error ? err.message : String(err)),
						isError: true,
					};
				}
				// Write back to assistant message tool-call block (single source of truth).
				toolCall.arguments = validatedArgs;
			}
		}

		// Core-owned approval policy gate: evaluated on canonical tool name + final validated args only.
		// Never reads untrusted flags on the AgentTool definition.
		if (config.approvalPolicy) {
			const policyArgs = Object.freeze({ ...validatedArgs });
			const resolution = resolveToolApproval(config.approvalPolicy, toolCall.name, policyArgs);
			switch (resolution.mode) {
				case "allow":
					recordApprovalDecision(config, {
						toolCallId: toolCall.id,
						toolName: toolCall.name,
						args: policyArgs,
						policyMode: "allow",
						outcome: "allowed_by_policy",
						approved: true,
						reason: resolution.reason,
						decidedBy: "core-policy",
						timestamp: Date.now(),
					});
					break;
				case "deny": {
					const reason =
						resolution.reason ?? `Tool "${toolCall.name}" is denied by agent core approval policy`;
					recordApprovalDecision(config, {
						toolCallId: toolCall.id,
						toolName: toolCall.name,
						args: policyArgs,
						policyMode: "deny",
						outcome: "denied_by_policy",
						approved: false,
						reason,
						decidedBy: "core-policy",
						timestamp: Date.now(),
					});
					return {
						kind: "blocked",
						result: createErrorToolResult(reason),
						args: validatedArgs,
					};
				}
				case "ask": {
					if (isHardAbort(signal)) {
						const reason = abortReasonText(signal);
						recordApprovalDecision(config, {
							toolCallId: toolCall.id,
							toolName: toolCall.name,
							args: policyArgs,
							policyMode: "ask",
							outcome: "aborted",
							approved: false,
							reason,
							timestamp: Date.now(),
						});
						return {
							kind: "aborted",
							result: createErrorToolResult(`Tool call "${toolCall.name}" was not executed: ${reason}`),
							args: validatedArgs,
						};
					}
					if (!config.requestApproval) {
						recordApprovalDecision(config, {
							toolCallId: toolCall.id,
							toolName: toolCall.name,
							args: policyArgs,
							policyMode: "ask",
							outcome: "missing_handler",
							approved: false,
							reason: MISSING_APPROVAL_HANDLER_REASON,
							decidedBy: "core-policy",
							timestamp: Date.now(),
						});
						return {
							kind: "blocked",
							result: createErrorToolResult(MISSING_APPROVAL_HANDLER_REASON),
							args: validatedArgs,
						};
					}

					const req: ToolApprovalRequest = {
						toolCallId: toolCall.id,
						toolName: toolCall.name,
						args: policyArgs,
						mode: "ask",
						reason: resolution.reason,
						sessionId: config.sessionId,
					};

					let decisionOutcome;
					try {
						decisionOutcome = await awaitWithAbort(() => config.requestApproval!(req, signal), signal);
					} catch (err) {
						if (isHardAbort(signal)) {
							const reason = abortReasonText(signal);
							recordApprovalDecision(config, {
								toolCallId: toolCall.id,
								toolName: toolCall.name,
								args: policyArgs,
								policyMode: "ask",
								outcome: "aborted",
								approved: false,
								reason,
								timestamp: Date.now(),
							});
							return {
								kind: "aborted",
								result: createErrorToolResult(`Tool call "${toolCall.name}" was not executed: ${reason}`),
								args: validatedArgs,
							};
						}
						const errMsg = err instanceof Error ? err.message : String(err);
						recordApprovalDecision(config, {
							toolCallId: toolCall.id,
							toolName: toolCall.name,
							args: policyArgs,
							policyMode: "ask",
							outcome: "handler_error",
							approved: false,
							reason: errMsg,
							timestamp: Date.now(),
						});
						return {
							kind: "blocked",
							result: createErrorToolResult(
								`Approval handler failed for tool "${toolCall.name}": ${errMsg}`,
							),
							args: validatedArgs,
						};
					}

					if (decisionOutcome.aborted || isHardAbort(signal)) {
						const reason = abortReasonText(signal);
						recordApprovalDecision(config, {
							toolCallId: toolCall.id,
							toolName: toolCall.name,
							args: policyArgs,
							policyMode: "ask",
							outcome: "aborted",
							approved: false,
							reason,
							timestamp: Date.now(),
						});
						return {
							kind: "aborted",
							result: createErrorToolResult(`Tool call "${toolCall.name}" was not executed: ${reason}`),
							args: validatedArgs,
						};
					}

					const decision = decisionOutcome.value;
					if (decision && decision.approved === true) {
						recordApprovalDecision(config, {
							toolCallId: toolCall.id,
							toolName: toolCall.name,
							args: policyArgs,
							policyMode: "ask",
							outcome: "approved",
							approved: true,
							reason: decision.reason,
							decidedBy: decision.decidedBy,
							timestamp: Date.now(),
						});
						break;
					}

					const denialReason =
						decision?.reason && decision.reason.trim().length > 0
							? decision.reason
							: `Tool "${toolCall.name}" was denied by approval handler`;
					recordApprovalDecision(config, {
						toolCallId: toolCall.id,
						toolName: toolCall.name,
						args: policyArgs,
						policyMode: "ask",
						outcome: "denied",
						approved: false,
						reason: denialReason,
						decidedBy: decision?.decidedBy,
						timestamp: Date.now(),
					});
					return {
						kind: "blocked",
						result: createErrorToolResult(denialReason),
						args: validatedArgs,
					};
				}
				default: {
					const _exhaustive: never = resolution.mode;
					return _exhaustive;
				}
			}
		}

		if (isHardAbort(signal)) {
			return {
				kind: "aborted",
				result: createErrorToolResult(`Tool call "${toolCall.name}" was not executed: ${abortReasonText(signal)}`),
				args: validatedArgs,
			};
		}

		return { kind: "prepared", toolCall, tool, args: validatedArgs };
	} catch (error) {
		return {
			kind: "immediate",
			result: createErrorToolResult(error instanceof Error ? error.message : String(error)),
			isError: true,
		};
	}
}

async function executePrepared(
	prepared: Extract<Prepared, { kind: "prepared" }>,
	signal: AbortSignal | undefined,
	emit: AgentEventSink,
	batchCtx: ToolCallContext,
): Promise<{ result: AgentToolResult; isError: boolean; aborted: boolean }> {
	if (isHardAbort(signal)) {
		return {
			result: createErrorToolResult(`Tool call "${prepared.toolCall.name}" was not executed: ${abortReasonText(signal)}`),
			isError: true,
			aborted: true,
		};
	}

	let settled = false;
	try {
		const outcome = await awaitWithAbort(
			() =>
				prepared.tool.execute(
					prepared.toolCall.id,
					prepared.args as never,
					signal,
					(partialResult) => {
						if (settled || isHardAbort(signal)) return;
						void emit({
							type: "tool_execution_update",
							toolCallId: prepared.toolCall.id,
							toolName: prepared.toolCall.name,
							args: prepared.args,
							partialResult,
						});
					},
					{ toolCall: batchCtx },
				),
			signal,
			{ deferAbortToMicrotask: true },
		);
		if (outcome.aborted) {
			return {
				result: createErrorToolResult(abortReasonText(signal)),
				isError: true,
				aborted: true,
			};
		}
		const result = outcome.value;
		return { result, isError: result.isError === true, aborted: false };
	} catch (error) {
		return {
			result: createErrorToolResult(error instanceof Error ? error.message : String(error)),
			isError: true,
			aborted: isHardAbort(signal),
		};
	} finally {
		settled = true;
	}
}
