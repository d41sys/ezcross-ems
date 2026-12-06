/**
 * Stateful Agent wrapper around the agent loop.
 *
 * Design adapted from oh-my-pi (omp) packages/agent Agent — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-core; no omp source copied verbatim.
 */

import {
	type ImageContent,
	type Message,
	type Model,
	type StreamFn,
	type TextContent,
	emptyUsage,
} from "@ezcross/ezc-ai";
import { agentLoop, agentLoopContinue, unpairedToolCallTail } from "./agent-loop.ts";
import type {
	AgentContext,
	AgentEvent,
	AgentLoopConfig,
	AgentMessage,
	AgentOptions,
	AgentState,
	AgentTool,
	ApprovalHandler,
	CoreApprovalPolicy,
	QueueMode,
	ToolApprovalAuditRecord,
} from "./types.ts";

export class AgentBusyError extends Error {
	constructor(message = "Agent is already processing a prompt. Use steer() or followUp() to queue messages, or wait for completion.") {
		super(message);
		this.name = "AgentBusyError";
	}
}

const DEFAULT_MODEL: Model = {
	id: "default",
	name: "default",
	api: "mock",
	provider: "mock",
	baseUrl: "mock://",
	reasoning: false,
	input: ["text"],
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
	contextWindow: 128_000,
	maxTokens: 8192,
};

function defaultConvertToLlm(messages: AgentMessage[]): Message[] {
	return messages.filter(
		(m): m is Message => m.role === "user" || m.role === "assistant" || m.role === "toolResult",
	);
}

class PendingMessageQueue {
	mode: QueueMode;
	#items: AgentMessage[] = [];

	constructor(mode: QueueMode = "one-at-a-time") {
		this.mode = mode;
	}

	enqueue(message: AgentMessage): void {
		this.#items.push(message);
	}

	clear(): void {
		this.#items = [];
	}

	hasItems(): boolean {
		return this.#items.length > 0;
	}

	peek(): AgentMessage[] {
		if (this.#items.length === 0) return [];
		if (this.mode === "all") return this.#items.slice();
		return this.#items.slice(0, 1);
	}

	drain(): AgentMessage[] {
		if (this.#items.length === 0) return [];
		if (this.mode === "all") {
			const all = this.#items.slice();
			this.#items = [];
			return all;
		}
		return [this.#items.shift()!];
	}

	snapshot(): AgentMessage[] {
		return this.#items.slice();
	}

	replace(messages: AgentMessage[]): void {
		this.#items = messages.slice();
	}
}

type ActiveRun = {
	promise: Promise<void>;
	resolve: () => void;
	abortController: AbortController;
};

export class Agent {
	#state: AgentState;
	#listeners = new Set<(event: AgentEvent, signal: AbortSignal) => Promise<void> | void>();
	#steeringQueue: PendingMessageQueue;
	#followUpQueue: PendingMessageQueue;
	#activeRun?: ActiveRun;
	#beforeModelCall?: AgentOptions["beforeModelCall"];
	#approvalPolicy?: CoreApprovalPolicy;
	#requestApproval?: ApprovalHandler;
	#onApprovalDecision?: (record: ToolApprovalAuditRecord) => void;

	convertToLlm: (messages: AgentMessage[]) => Message[] | Promise<Message[]>;
	transformContext?: (messages: AgentMessage[], signal?: AbortSignal) => Promise<AgentMessage[]>;
	streamFunction: StreamFn;
	getApiKey?: AgentOptions["getApiKey"];
	beforeToolCall?: AgentOptions["beforeToolCall"];
	afterToolCall?: AgentOptions["afterToolCall"];
	onTurnEnd?: AgentOptions["onTurnEnd"];
	transformToolCallArguments?: AgentOptions["transformToolCallArguments"];
	syncContextBeforeModelCall?: AgentOptions["syncContextBeforeModelCall"];
	getModel?: () => Model;
	sessionId?: string;

	constructor(options: AgentOptions = {}) {
		const initial = options.initialState ?? {};
		this.#state = {
			systemPrompt: initial.systemPrompt ? [...initial.systemPrompt] : [],
			model: initial.model ?? DEFAULT_MODEL,
			tools: initial.tools ? [...initial.tools] : [],
			messages: initial.messages ? [...initial.messages] : [],
			isStreaming: false,
			streamMessage: null,
			pendingToolCalls: new Set(),
			error: undefined,
		};
		this.convertToLlm = options.convertToLlm ?? defaultConvertToLlm;
		this.transformContext = options.transformContext;
		this.streamFunction = options.streamFn ?? (() => {
			throw new Error("No stream function configured");
		});
		this.getApiKey = options.getApiKey;
		this.beforeToolCall = options.beforeToolCall;
		this.afterToolCall = options.afterToolCall;
		this.onTurnEnd = options.onTurnEnd;
		this.transformToolCallArguments = options.transformToolCallArguments;
		this.syncContextBeforeModelCall = options.syncContextBeforeModelCall;
		this.getModel = options.getModel;
		this.#beforeModelCall = options.beforeModelCall;
		this.#approvalPolicy = options.approvalPolicy;
		this.#requestApproval = options.requestApproval;
		this.#onApprovalDecision = options.onApprovalDecision;
		this.sessionId = options.sessionId;
		this.#steeringQueue = new PendingMessageQueue(options.steeringMode ?? "one-at-a-time");
		this.#followUpQueue = new PendingMessageQueue(options.followUpMode ?? "one-at-a-time");
	}

	get state(): AgentState {
		return this.#state;
	}

	setBeforeModelCall(fn: AgentOptions["beforeModelCall"]): void {
		this.#beforeModelCall = fn;
	}

	get approvalPolicy(): CoreApprovalPolicy | undefined {
		return this.#approvalPolicy;
	}

	setApprovalPolicy(policy: CoreApprovalPolicy | undefined): void {
		this.#approvalPolicy = policy;
	}

	get requestApproval(): ApprovalHandler | undefined {
		return this.#requestApproval;
	}

	setApprovalHandler(handler: ApprovalHandler | undefined): void {
		this.#requestApproval = handler;
	}

	get onApprovalDecision(): ((record: ToolApprovalAuditRecord) => void) | undefined {
		return this.#onApprovalDecision;
	}

	setOnApprovalDecision(fn: ((record: ToolApprovalAuditRecord) => void) | undefined): void {
		this.#onApprovalDecision = fn;
	}

	setSteeringMode(mode: QueueMode): void {
		this.#steeringQueue.mode = mode;
	}

	getSteeringMode(): QueueMode {
		return this.#steeringQueue.mode;
	}

	setFollowUpMode(mode: QueueMode): void {
		this.#followUpQueue.mode = mode;
	}

	getFollowUpMode(): QueueMode {
		return this.#followUpQueue.mode;
	}

	setTools(tools: AgentTool[]): void {
		this.#state.tools = tools;
	}

	setSystemPrompt(v: string[] | string): void {
		this.#state.systemPrompt = Array.isArray(v) ? [...v] : [v];
	}

	setModel(model: Model): void {
		this.#state.model = model;
	}

	replaceMessages(ms: AgentMessage[]): void {
		this.#state.messages = ms.slice();
	}

	appendMessage(m: AgentMessage): void {
		this.#state.messages.push(m);
	}

	popMessage(): AgentMessage | undefined {
		const removed = this.#state.messages.pop();
		if (removed && this.#state.streamMessage === removed) {
			this.#state.streamMessage = null;
		}
		return removed;
	}

	clearMessages(): void {
		this.#state.messages.length = 0;
	}

	steer(message: AgentMessage): void {
		this.#steeringQueue.enqueue(message);
	}

	followUp(message: AgentMessage): void {
		this.#followUpQueue.enqueue(message);
	}

	clearSteeringQueue(): void {
		this.#steeringQueue.clear();
	}

	clearFollowUpQueue(): void {
		this.#followUpQueue.clear();
	}

	clearAllQueues(): void {
		this.clearSteeringQueue();
		this.clearFollowUpQueue();
	}

	hasQueuedMessages(): boolean {
		return this.#steeringQueue.hasItems() || this.#followUpQueue.hasItems();
	}

	peekQueuedMessages(): AgentMessage[] {
		const steering = this.#steeringQueue.peek();
		return steering.length > 0 ? steering : this.#followUpQueue.peek();
	}

	peekSteeringQueue(): readonly AgentMessage[] {
		return this.#steeringQueue.snapshot();
	}

	peekFollowUpQueue(): readonly AgentMessage[] {
		return this.#followUpQueue.snapshot();
	}

	get signal(): AbortSignal | undefined {
		return this.#activeRun?.abortController.signal;
	}

	abort(reason?: unknown): void {
		this.#activeRun?.abortController.abort(reason);
	}

	waitForIdle(): Promise<void> {
		return this.#activeRun?.promise ?? Promise.resolve();
	}

	subscribe(listener: (event: AgentEvent, signal?: AbortSignal) => Promise<void> | void): () => void {
		const wrapped = (event: AgentEvent, signal: AbortSignal) => listener(event, signal);
		this.#listeners.add(wrapped);
		return () => this.#listeners.delete(wrapped);
	}

	reset(): void {
		if (this.#activeRun || this.#state.isStreaming) {
			throw new Error("Agent is already processing. Wait for completion before resetting.");
		}
		this.#state.messages = [];
		this.#state.isStreaming = false;
		this.#state.streamMessage = null;
		this.#state.pendingToolCalls = new Set();
		this.#state.error = undefined;
		this.clearAllQueues();
	}

	async prompt(message: AgentMessage | AgentMessage[]): Promise<void>;
	async prompt(input: string, images?: ImageContent[]): Promise<void>;
	async prompt(input: string | AgentMessage | AgentMessage[], images?: ImageContent[]): Promise<void> {
		if (this.#state.isStreaming || this.#activeRun) {
			throw new AgentBusyError();
		}
		const messages = this.#normalizePromptInput(input, images);
		await this.#runPromptMessages(messages);
	}

	async continue(): Promise<void> {
		if (this.#state.isStreaming || this.#activeRun) {
			throw new AgentBusyError("Agent is already processing. Wait for completion before continuing.");
		}

		if (this.#state.messages.length === 0) {
			const queuedSteering = this.#steeringQueue.drain();
			if (queuedSteering.length > 0) {
				await this.#runPromptMessages(queuedSteering, { skipInitialSteeringPoll: true });
				return;
			}
			const queuedFollowUps = this.#followUpQueue.drain();
			if (queuedFollowUps.length > 0) {
				await this.#runPromptMessages(queuedFollowUps);
				return;
			}
			throw new Error("Cannot continue: no messages in context");
		}

		const lastMessage = this.#state.messages[this.#state.messages.length - 1];
		if (lastMessage?.role === "assistant") {
			if (unpairedToolCallTail(this.#state.messages)) {
				await this.#runContinuation();
				return;
			}
			const queuedSteering = this.#steeringQueue.drain();
			if (queuedSteering.length > 0) {
				await this.#runPromptMessages(queuedSteering, { skipInitialSteeringPoll: true });
				return;
			}
			const queuedFollowUps = this.#followUpQueue.drain();
			if (queuedFollowUps.length > 0) {
				await this.#runPromptMessages(queuedFollowUps);
				return;
			}
			throw new Error("Cannot continue from message role: assistant");
		}

		await this.#runContinuation();
	}

	#normalizePromptInput(
		input: string | AgentMessage | AgentMessage[],
		images?: ImageContent[],
	): AgentMessage[] {
		if (Array.isArray(input)) return input;
		if (typeof input !== "string") return [input];
		const content: Array<TextContent | ImageContent> = [{ type: "text", text: input }];
		if (images && images.length > 0) content.push(...images);
		return [{ role: "user", content, timestamp: Date.now() }];
	}

	async #runPromptMessages(
		messages: AgentMessage[],
		options: { skipInitialSteeringPoll?: boolean } = {},
	): Promise<void> {
		await this.#runWithLifecycle(async (signal) => {
			const stream = agentLoop(
				messages,
				this.#createContextSnapshot(),
				this.#createLoopConfig(options),
				signal,
				this.streamFunction,
			);
			for await (const event of stream) {
				await this.#processEvents(event);
			}
		});
	}

	async #runContinuation(): Promise<void> {
		await this.#runWithLifecycle(async (signal) => {
			const stream = agentLoopContinue(
				this.#createContextSnapshot(),
				this.#createLoopConfig(),
				signal,
				this.streamFunction,
			);
			for await (const event of stream) {
				await this.#processEvents(event);
			}
		});
	}

	#createContextSnapshot(): AgentContext {
		return {
			systemPrompt: this.#state.systemPrompt.slice(),
			messages: this.#state.messages.slice(),
			tools: this.#state.tools.slice(),
		};
	}

	#createLoopConfig(options: { skipInitialSteeringPoll?: boolean } = {}): AgentLoopConfig {
		let skipInitialSteeringPoll = options.skipInitialSteeringPoll === true;
		return {
			model: this.#state.model,
			sessionId: this.sessionId,
			beforeToolCall: this.beforeToolCall,
			afterToolCall: this.afterToolCall,
			beforeModelCall: this.#beforeModelCall,
			approvalPolicy: this.#approvalPolicy,
			requestApproval: this.#requestApproval,
			onApprovalDecision: this.#onApprovalDecision,
			onTurnEnd: this.onTurnEnd,
			transformToolCallArguments: this.transformToolCallArguments,
			syncContextBeforeModelCall: async (context, signal) => {
				// Refresh tools/system prompt from live agent state each model call.
				context.tools = this.#state.tools.slice();
				context.systemPrompt = this.#state.systemPrompt.slice();
				await this.syncContextBeforeModelCall?.(context, signal);
			},
			getModel: this.getModel ?? (() => this.#state.model),
			convertToLlm: this.convertToLlm,
			transformContext: this.transformContext,
			getApiKey: this.getApiKey,
			getSteeringMessages: async () => {
				if (skipInitialSteeringPoll) {
					skipInitialSteeringPoll = false;
					return [];
				}
				return this.#steeringQueue.drain();
			},
			getFollowUpMessages: async () => this.#followUpQueue.drain(),
		};
	}

	async #runWithLifecycle(executor: (signal: AbortSignal) => Promise<void>): Promise<void> {
		if (this.#activeRun) throw new AgentBusyError("Agent is already processing.");

		const abortController = new AbortController();
		let resolvePromise = () => {};
		const promise = new Promise<void>((resolve) => {
			resolvePromise = resolve;
		});
		this.#activeRun = { promise, resolve: resolvePromise, abortController };
		this.#state.isStreaming = true;
		this.#state.streamMessage = null;
		this.#state.error = undefined;

		try {
			await executor(abortController.signal);
		} catch (error) {
			await this.#handleRunFailure(error, abortController.signal.aborted);
		} finally {
			this.#finishRun();
		}
	}

	async #handleRunFailure(error: unknown, aborted: boolean): Promise<void> {
		const failureMessage = {
			role: "assistant" as const,
			content: [{ type: "text" as const, text: "" }],
			api: this.#state.model.api,
			provider: this.#state.model.provider,
			model: this.#state.model.id,
			usage: emptyUsage(),
			stopReason: aborted ? ("aborted" as const) : ("error" as const),
			errorMessage: error instanceof Error ? error.message : String(error),
			timestamp: Date.now(),
		};
		await this.#processEvents({ type: "message_start", message: failureMessage });
		await this.#processEvents({ type: "message_end", message: failureMessage });
		await this.#processEvents({ type: "turn_end", message: failureMessage, toolResults: [] });
		await this.#processEvents({ type: "agent_end", messages: [failureMessage] });
	}

	#finishRun(): void {
		this.#state.isStreaming = false;
		this.#state.streamMessage = null;
		this.#state.pendingToolCalls = new Set();
		this.#activeRun?.resolve();
		this.#activeRun = undefined;
	}

	async #processEvents(event: AgentEvent): Promise<void> {
		switch (event.type) {
			case "message_start":
				this.#state.streamMessage = event.message;
				break;
			case "message_update":
				this.#state.streamMessage = event.message;
				break;
			case "message_end":
				this.#state.streamMessage = null;
				this.#state.messages.push(event.message);
				break;
			case "tool_execution_start": {
				const pending = new Set(this.#state.pendingToolCalls);
				pending.add(event.toolCallId);
				this.#state.pendingToolCalls = pending;
				break;
			}
			case "tool_execution_end": {
				const pending = new Set(this.#state.pendingToolCalls);
				pending.delete(event.toolCallId);
				this.#state.pendingToolCalls = pending;
				break;
			}
			case "turn_end":
				if (event.message.role === "assistant" && event.message.errorMessage) {
					this.#state.error = event.message.errorMessage;
				}
				break;
			case "agent_end":
				this.#state.streamMessage = null;
				break;
		}

		const signal = this.#activeRun?.abortController.signal;
		if (!signal) {
			// Outside active run (failure path after finish) — still notify listeners with dummy.
			const dummy = new AbortController().signal;
			for (const listener of this.#listeners) {
				await listener(event, dummy);
			}
			return;
		}
		for (const listener of this.#listeners) {
			await listener(event, signal);
		}
	}
}
