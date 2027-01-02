/**
 * AgentSession: owns one Agent, its tools, extensions, model, id and log.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent session/agent-session — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import type { Model, StreamFn, ToolResultMessage, UserMessage } from "@ezcross/ezc-ai";
import { Agent, type AgentEvent, type AgentMessage, type AgentOptions } from "@ezcross/ezc-core";
import { ExtensionRunner } from "../extensions/runner.ts";
import type {
	ApprovalDecision,
	ApprovalRequest,
	Approver,
	Asker,
	ExtensionAPI,
	ExtensionContext,
	ExtensionEventMap,
	ExtensionEventName,
	ExtensionFactory,
	ExtensionHandler,
	QuestionAnswer,
	QuestionRequest,
	QuestionRequestedEvent,
	QuestionResolvedEvent,
	SendMessageOptions,
	SessionStopReason,
	ToolApprovalRequestedEvent,
	ToolApprovalResolvedEvent,
} from "../extensions/types.ts";
import type { EzcTool } from "../tool.ts";
import { assertToolManifestMatches, CURATED_SESSION_TOOL_MANIFEST, type ToolManifest } from "../ems/tool-manifest.ts";
import type { AuditSink, AuditStatus } from "./audit-sink.ts";
import { APPROVAL_ENTRY, OUTCOME_ENTRY, restoreSession, SessionLog } from "./session-log.ts";

export interface SessionOutcomeEvent {
	type: "session_outcome";
	sessionId: string;
	reason: SessionStopReason;
	modelId: string;
}

/** The backend audit copy changed state (`ok` ↔ `degraded`); the run itself is not affected. */
export interface AuditStatusEvent extends AuditStatus {
	type: "audit_status";
	sessionId: string;
}
export type AgentSessionEvent =
	| AgentEvent
	| ToolApprovalRequestedEvent
	| ToolApprovalResolvedEvent
	| QuestionRequestedEvent
	| QuestionResolvedEvent
	| SessionOutcomeEvent
	| AuditStatusEvent;
export type AgentSessionEventListener = (event: AgentSessionEvent) => void | Promise<void>;

export interface AgentSessionOptions {
	model: Model;
	streamFn: StreamFn;
	/** Path of the JSONL log to create. */
	sessionFile: string;
	sessionId?: string;
	systemPrompt?: string | string[];
	tools?: EzcTool[];
	extensions?: ExtensionFactory[];
	/** Decides `prompt`-policy tool calls. Without one, every such call is declined. */
	approver?: Approver;
	/** Puts `ask_user` questions to the user. Without one, every question resolves as cancelled (headless sessions). */
	asker?: Asker;
	getApiKey?: AgentOptions["getApiKey"];
	/** Mirrors the log to the backend (§7.4). Without one nothing leaves the machine. */
	auditSink?: AuditSink;
	/**
	 * Pinned tool manifest enforced at startup (`create` and `resume`) after extensions register tools.
	 * Refuses to start (`ToolManifestDriftError`) if any tool was added, removed, or schema-changed.
	 */
	expectedToolManifest?: ToolManifest;
	/**
	 * When true, enforces `expectedToolManifest` (defaulting to `CURATED_SESSION_TOOL_MANIFEST`) at startup.
	 * Providing `expectedToolManifest` enables enforcement unless `enforceToolManifest` is explicitly `false`.
	 */
	enforceToolManifest?: boolean;
}

export type ResumeOptions = Omit<AgentSessionOptions, "sessionFile" | "sessionId">;

/** Fail closed when the host wired no approver. */
const NO_APPROVER: Approver = async () => ({ approved: false, approver: "none", reason: "no approver configured" });

/** A headless session has nobody to ask: the question is cancelled, never guessed. */
const NO_ASKER: Asker = async () => ({ cancelled: true });

export class SessionBusyError extends Error {
	constructor() {
		super("Session is already running a prompt; use steer() or followUp().");
		this.name = "SessionBusyError";
	}
}

export class AgentSession {
	readonly agent: Agent;
	readonly #log: SessionLog;
	readonly #runner = new ExtensionRunner();
	readonly #tools = new Map<string, EzcTool>();
	readonly #listeners = new Set<AgentSessionEventListener>();
	readonly #approver: Approver;
	readonly #asker: Asker;
	readonly #ctx: ExtensionContext;
	readonly #audit: AuditSink | undefined;
	readonly #expectedToolManifest: ToolManifest | undefined;
	#requestedStop: SessionStopReason | undefined;
	#gateStopped = false;
	#aborted = false;
	#turnIndex = 0;
	#lastOutcome: SessionStopReason | undefined;

	private constructor(log: SessionLog, options: ResumeOptions, messages: AgentMessage[]) {
		this.#log = log;
		this.#approver = options.approver ?? NO_APPROVER;
		this.#asker = options.asker ?? NO_ASKER;
		const prompt = options.systemPrompt ?? [];
		this.agent = new Agent({
			initialState: { model: options.model, systemPrompt: Array.isArray(prompt) ? prompt : [prompt], messages },
			streamFn: options.streamFn,
			getApiKey: options.getApiKey,
			sessionId: log.header.id,
			transformContext: async messages => this.#runner.context(messages, this.#ctx),
			beforeModelCall: () => {
				if (!this.#requestedStop) return undefined;
				this.#gateStopped = true;
				return { stop: true, reason: this.#requestedStop };
			},
			beforeToolCall: async ({ toolCall, args }, signal) => {
				const verdict = await this.#runner.toolCall(
					{ type: "tool_call", toolCallId: toolCall.id, toolName: toolCall.name, input: args, signal },
					this.#ctx,
				);
				if (!verdict) return undefined;
				return verdict.block ? { block: true, reason: verdict.reason } : { args: verdict.input };
			},
			afterToolCall: async ({ toolCall, args, result, isError }) =>
				this.#runner.toolResult(
					{
						type: "tool_result",
						toolCallId: toolCall.id,
						toolName: toolCall.name,
						input: args,
						content: result.content,
						details: result.details,
						isError,
					},
					this.#ctx,
				),
			onTurnEnd: async (_messages, _signal, turn) => {
				if (!turn || turn.message.role !== "assistant") return;
				await this.#runner.notify(
					"turn_end",
					{ type: "turn_end", turnIndex: this.#turnIndex++, message: turn.message, toolResults: turn.toolResults as ToolResultMessage[] },
					this.#ctx,
				);
			},
		});
		const session = this;
		this.#ctx = {
			sessionId: log.header.id,
			get model() {
				return session.model;
			},
			isIdle: () => !this.agent.state.isStreaming,
			hasPendingMessages: () => this.agent.hasQueuedMessages(),
			abort: () => this.abort(),
			stop: reason => {
				this.#requestedStop ??= reason;
			},
			requestApproval: (request, signal) => this.#requestApproval(request, signal),
			requestQuestion: (request, signal) => this.#askQuestion(request, signal),
		};
		for (const tool of options.tools ?? []) this.#addTool(tool);
		this.agent.subscribe(event => this.#onAgentEvent(event));
		this.#expectedToolManifest =
			options.enforceToolManifest === false
				? undefined
				: (options.expectedToolManifest ?? (options.enforceToolManifest ? CURATED_SESSION_TOOL_MANIFEST : undefined));
		this.#audit = options.auditSink;
		this.#audit?.subscribe(status => {
			void this.#emit({ type: "audit_status", sessionId: log.header.id, ...status }).catch(() => {});
		});
		this.#audit?.attach(log);
	}

	/** Start a new session and its log. Throws if an extension rejects the setup (e.g. unknown tool level). */
	static async create(options: AgentSessionOptions): Promise<AgentSession> {
		const log = SessionLog.create(options.sessionFile, options.sessionId ?? crypto.randomUUID());
		log.appendModelChange(options.model.provider, options.model.id);
		const session = new AgentSession(log, options, []);
		await session.#start(options.extensions ?? []);
		return session;
	}

	/** Reopen a session file: transcript restored, new entries appended to the same file. */
	static async resume(sessionFile: string, options: ResumeOptions): Promise<AgentSession> {
		const log = SessionLog.open(sessionFile, {
			recoverCorruptLines: true,
			onCorruptLine: ({ line, reason }) => process.stderr.write(`[session-log] ${sessionFile}:${line} is left out: ${reason}\n`),
		});
		const restored = restoreSession(log);
		if (restored.modelId !== options.model.id || restored.provider !== options.model.provider) {
			log.appendModelChange(options.model.provider, options.model.id);
		}
		const session = new AgentSession(log, options, restored.messages);
		await session.#start(options.extensions ?? []);
		return session;
	}

	get sessionId(): string {
		return this.#log.header.id;
	}

	get sessionFile(): string {
		return this.#log.file;
	}

	get model(): Model {
		return this.agent.state.model;
	}

	get messages(): readonly AgentMessage[] {
		return this.agent.state.messages;
	}

	get tools(): EzcTool[] {
		return [...this.#tools.values()];
	}

	get lastOutcome(): SessionStopReason | undefined {
		return this.#lastOutcome;
	}

	setModel(model: Model): void {
		this.agent.setModel(model);
		this.#log.appendModelChange(model.provider, model.id);
	}

	subscribe(listener: AgentSessionEventListener): () => void {
		this.#listeners.add(listener);
		return () => this.#listeners.delete(listener);
	}

	/** Run one prompt to completion; resolves with the outcome written to the log. */
	async prompt(text: string): Promise<SessionStopReason> {
		if (this.agent.state.isStreaming) throw new SessionBusyError();
		this.#requestedStop = undefined;
		this.#gateStopped = false;
		this.#aborted = false;
		await this.agent.prompt(text);
		return this.#finishRun();
	}

	steer(text: string): void {
		this.agent.steer(userMessage(text, { steering: true }));
	}

	followUp(text: string): void {
		this.agent.followUp(userMessage(text));
	}

	abort(): void {
		if (this.agent.state.isStreaming) this.#aborted = true;
		this.agent.abort();
	}

	waitForIdle(): Promise<void> {
		return this.agent.waitForIdle();
	}

	/** Send what the audit copy still owes the backend (capped, never throws); then stop mirroring. */
	async close(): Promise<void> {
		await this.#audit?.close();
	}

	async #start(factories: ExtensionFactory[]): Promise<void> {
		const api: ExtensionAPI = {
			on: <K extends ExtensionEventName>(
				event: K,
				handler: ExtensionHandler<ExtensionEventMap[K][0], ExtensionEventMap[K][1]>,
			) => this.#runner.add(event, handler),
			registerTool: tool => this.#addTool(tool),
			getAllTools: () => this.tools,
			sendMessage: (text, options) => this.#sendMessage(text, options),
			appendEntry: (customType, data) => {
				this.#log.appendCustom(customType, data);
			},
			getEntries: () => this.#log.entries,
		} as ExtensionAPI;
		for (const factory of factories) await factory(api);
		if (this.#expectedToolManifest) {
			assertToolManifestMatches(this.tools, this.#expectedToolManifest);
		}
		await this.#runner.notify("session_start", { type: "session_start", sessionId: this.sessionId }, this.#ctx);
		if (this.#expectedToolManifest) {
			assertToolManifestMatches(this.tools, this.#expectedToolManifest);
		}
	}

	#addTool(tool: EzcTool): void {
		if (this.#tools.has(tool.name)) throw new Error(`Duplicate tool name: ${tool.name}`);
		this.#tools.set(tool.name, tool);
		this.agent.setTools(this.tools);
	}

	#sendMessage(text: string, options: SendMessageOptions = {}): void {
		const message = userMessage(text, { synthetic: true, steering: options.deliverAs !== "followUp" });
		if (options.deliverAs === "followUp") this.agent.followUp(message);
		else this.agent.steer(message);
	}

	/** Puts a question to the asker and resolves with its answer; `cancelled` on abort or when asking fails. Emits the open and the settle for hosts. */
	async #askQuestion(request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer> {
		if (signal?.aborted) return { cancelled: true };
		const requested: QuestionRequestedEvent = { type: "question_requested", sessionId: this.sessionId, ...request };
		await this.#emit(requested);
		const answer = await this.#answerQuestion(request, signal);
		const resolved: QuestionResolvedEvent = {
			type: "question_resolved",
			sessionId: this.sessionId,
			toolCallId: request.toolCallId,
			...(answer.cancelled ? { cancelled: true } : answer),
		};
		await this.#emit(resolved);
		return answer;
	}

	/** The asker's answer, or cancelled the moment the run's signal fires, whichever comes first. */
	async #answerQuestion(request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer> {
		const cancelled: QuestionAnswer = { cancelled: true };
		const { promise: aborted, resolve } = Promise.withResolvers<QuestionAnswer>();
		const onAbort = () => resolve(cancelled);
		signal?.addEventListener("abort", onAbort, { once: true });
		const answered = (async () => this.#asker(request, signal))().then(
			(answer): QuestionAnswer => (signal?.aborted ? cancelled : answer),
			(): QuestionAnswer => cancelled,
		);
		try {
			return await Promise.race([answered, aborted]);
		} finally {
			signal?.removeEventListener("abort", onAbort);
		}
	}

	async #requestApproval(request: ApprovalRequest, signal?: AbortSignal): Promise<ApprovalDecision> {
		const requested: ToolApprovalRequestedEvent = { type: "tool_approval_requested", sessionId: this.sessionId, ...request };
		await this.#emit(requested);
		await this.#runner.notify("tool_approval_requested", requested, this.#ctx);
		const decision = await this.#decide(request, signal);
		this.#log.appendCustom(APPROVAL_ENTRY, { ...request, ...decision });
		// The approval must be on the backend before the approved tool runs; an abort must not wait.
		if (!decision.aborted) await this.#audit?.flush();
		const resolved: ToolApprovalResolvedEvent = {
			type: "tool_approval_resolved",
			sessionId: this.sessionId,
			toolCallId: request.toolCallId,
			toolName: request.toolName,
			approved: decision.approved,
			approver: decision.approver,
			reason: decision.reason,
			...(decision.aborted ? { aborted: true } : {}),
		};
		await this.#emit(resolved);
		await this.#runner.notify("tool_approval_resolved", resolved, this.#ctx);
		return decision;
	}

	/** The approver's answer, or "declined: aborted" the moment the run's signal fires, whichever comes first. */
	async #decide(request: ApprovalRequest, signal?: AbortSignal): Promise<ApprovalDecision> {
		const abortedDecision: ApprovalDecision = { approved: false, approver: "abort", reason: "run aborted while the approval was pending", aborted: true };
		if (signal?.aborted) return abortedDecision;
		let onAbort: (() => void) | undefined;
		const aborted = new Promise<ApprovalDecision>(resolve => {
			onAbort = () => resolve(abortedDecision);
			signal?.addEventListener("abort", onAbort, { once: true });
		});
		const answered = this.#approver(request, signal).then(
			(decision): ApprovalDecision => (signal?.aborted ? abortedDecision : decision),
			(error): ApprovalDecision => ({ approved: false, approver: "error", reason: error instanceof Error ? error.message : String(error) }),
		);
		try {
			return await Promise.race([answered, aborted]);
		} finally {
			if (onAbort) signal?.removeEventListener("abort", onAbort);
		}
	}

	async #onAgentEvent(event: AgentEvent): Promise<void> {
		if (event.type === "message_end") this.#log.appendMessage(event.message);
		await this.#emit(event);
	}

	async #finishRun(): Promise<SessionStopReason> {
		const reason = this.#outcomeReason();
		this.#lastOutcome = reason;
		this.#log.appendCustom(OUTCOME_ENTRY, { reason, modelId: this.model.id });
		await this.#audit?.flush();
		await this.#runner.notify("agent_end", { type: "agent_end", messages: this.agent.state.messages, reason }, this.#ctx);
		await this.#emit({ type: "session_outcome", sessionId: this.sessionId, reason, modelId: this.model.id });
		return reason;
	}

	#outcomeReason(): SessionStopReason {
		if (this.#aborted) return "aborted";
		if (this.#gateStopped && this.#requestedStop) return this.#requestedStop;
		const messages = this.agent.state.messages;
		const last = messages[messages.length - 1];
		if (last?.role === "assistant") {
			if (last.stopReason === "aborted") return "aborted";
			if (last.stopReason === "error") return "error";
		}
		return "completed";
	}

	async #emit(event: AgentSessionEvent): Promise<void> {
		for (const listener of this.#listeners) await listener(event);
	}
}

function userMessage(text: string, flags: Pick<UserMessage, "synthetic" | "steering"> = {}): UserMessage {
	return { role: "user", content: [{ type: "text", text }], timestamp: Date.now(), ...flags };
}
