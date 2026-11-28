/**
 * Extension API: the trimmed surface EMS policy extensions need.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent extensibility/extensions — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import type { AssistantMessage, ImageContent, Model, TextContent, ToolResultMessage } from "@ezcross/ezc-ai";
import type { AgentMessage } from "@ezcross/ezc-core";
import type { SessionEntry } from "../session/session-log.ts";
import type { EzcTool, ToolLevel } from "../tool.ts";

/** Why a run ended; written to the session log as the outcome. */
export type SessionStopReason = "completed" | "budget_turns" | "budget_tokens" | "loop" | "aborted" | "error";

export interface SessionStartEvent {
	type: "session_start";
	sessionId: string;
}

/** Fired before a tool executes. Can block or replace its input. */
export interface ToolCallEvent {
	type: "tool_call";
	toolCallId: string;
	toolName: string;
	input: Record<string, unknown>;
	/** The run's abort signal; handlers that wait (approval) must stop waiting when it fires. */
	signal?: AbortSignal;
}

export interface ToolCallEventResult {
	block?: boolean;
	reason?: string;
	input?: Record<string, unknown>;
}

/** Fired after a tool executes. Handlers run in order; each sees the previous replacement. */
export interface ToolResultEvent {
	type: "tool_result";
	toolCallId: string;
	toolName: string;
	input: Record<string, unknown>;
	content: Array<TextContent | ImageContent>;
	details: unknown;
	isError: boolean;
}

export interface ToolResultEventResult {
	content?: Array<TextContent | ImageContent>;
	details?: unknown;
	isError?: boolean;
}

/** Fired before each model request with the transcript about to be sent. */
export interface ContextEvent {
	type: "context";
	messages: AgentMessage[];
}

export interface ContextEventResult {
	messages?: AgentMessage[];
}

export interface TurnEndEvent {
	type: "turn_end";
	turnIndex: number;
	message: AssistantMessage;
	toolResults: ToolResultMessage[];
}

export interface AgentEndEvent {
	type: "agent_end";
	messages: AgentMessage[];
	reason: SessionStopReason;
}

export interface ToolApprovalRequestedEvent {
	type: "tool_approval_requested";
	sessionId: string;
	toolCallId: string;
	toolName: string;
	level: ToolLevel;
	input: Record<string, unknown>;
}

export interface ToolApprovalResolvedEvent {
	type: "tool_approval_resolved";
	sessionId: string;
	toolCallId: string;
	toolName: string;
	approved: boolean;
	/** Who decided (user id, "policy", test name...). Recorded for audit. */
	approver: string;
	reason?: string;
	/** True when the decision is "declined because the run was aborted". */
	aborted?: boolean;
}

export interface ApprovalRequest {
	toolCallId: string;
	toolName: string;
	level: ToolLevel;
	input: Record<string, unknown>;
}

export interface ApprovalDecision {
	approved: boolean;
	approver: string;
	reason?: string;
	/** Set by the session when the run was aborted while the decision was pending; never combined with `approved`. */
	aborted?: boolean;
}

/** Injected by the host (CLI prompt, WebSocket client, test script). */
export type Approver = (request: ApprovalRequest, signal?: AbortSignal) => Promise<ApprovalDecision>;

export interface QuestionOption {
	label: string;
	description?: string;
}

/** A pre-flight `confirm` issue the user is asked to accept. */
export interface ConfirmIssue {
	id: string;
	message: string;
}

/** A question the agent puts to the user (`ask_user`). `toolCallId` identifies it for the host. */
export interface QuestionRequest {
	toolCallId: string;
	question: string;
	options: QuestionOption[];
	/** Zero-based index into `options`. */
	recommended?: number;
	/** Issues the question asks the user to accept; hosts show their texts. */
	confirmIssues?: ConfirmIssue[];
}

export interface QuestionAnswer {
	/** The label of the chosen option. */
	selected?: string;
	/** Free text typed instead of choosing an option. */
	custom?: string;
	/** Who answered (user id, "cli:user", ...). Recorded for audit. */
	answeredBy?: string;
	/** Nobody answered: the run was aborted, the host has no way to ask, or it failed. */
	cancelled?: boolean;
}

/** Injected by the host (CLI prompt, WebSocket client, test script). Never auto-answers: a question has no safe default. */
export type Asker = (request: QuestionRequest, signal?: AbortSignal) => Promise<QuestionAnswer>;

export interface QuestionRequestedEvent extends QuestionRequest {
	type: "question_requested";
	sessionId: string;
}

export interface QuestionResolvedEvent {
	type: "question_resolved";
	sessionId: string;
	toolCallId: string;
	selected?: string;
	custom?: string;
	answeredBy?: string;
	/** True when nobody answered (see {@link QuestionAnswer.cancelled}). */
	cancelled?: boolean;
}

export interface ExtensionContext {
	readonly sessionId: string;
	readonly model: Model;
	isIdle(): boolean;
	hasPendingMessages(): boolean;
	abort(): void;
	/** EMS: end the run before the next model call with an auditable reason. */
	stop(reason: SessionStopReason): void;
	/** EMS: ask the session's approver; the decision is logged with the approver. */
	requestApproval(request: ApprovalRequest, signal?: AbortSignal): Promise<ApprovalDecision>;
	/** EMS: ask the session's asker; resolves `cancelled` on abort or when the host has no asker. Never rejects. */
	requestQuestion(request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer>;
}

export type ExtensionHandler<E, R = undefined> = (event: E, ctx: ExtensionContext) => Promise<R | void> | R | void;

export interface SendMessageOptions {
	deliverAs?: "steer" | "followUp";
}

export interface ExtensionAPI {
	on(event: "session_start", handler: ExtensionHandler<SessionStartEvent>): void;
	on(event: "tool_call", handler: ExtensionHandler<ToolCallEvent, ToolCallEventResult>): void;
	on(event: "tool_result", handler: ExtensionHandler<ToolResultEvent, ToolResultEventResult>): void;
	on(event: "context", handler: ExtensionHandler<ContextEvent, ContextEventResult>): void;
	on(event: "turn_end", handler: ExtensionHandler<TurnEndEvent>): void;
	on(event: "agent_end", handler: ExtensionHandler<AgentEndEvent>): void;
	on(event: "tool_approval_requested", handler: ExtensionHandler<ToolApprovalRequestedEvent>): void;
	on(event: "tool_approval_resolved", handler: ExtensionHandler<ToolApprovalResolvedEvent>): void;
	registerTool(tool: EzcTool): void;
	getAllTools(): EzcTool[];
	/** Queue a model-visible user message (steer: before the next model call; followUp: after the run). */
	sendMessage(text: string, options?: SendMessageOptions): void;
	/** Persist an extension-defined entry in the session log. */
	appendEntry<T = unknown>(customType: string, data?: T): void;
	/** The session log's entries so far (on resume: everything written before this run). */
	getEntries(): readonly SessionEntry[];
}

export type ExtensionFactory = (pi: ExtensionAPI) => void | Promise<void>;

export interface ExtensionEventMap {
	session_start: [SessionStartEvent, undefined];
	tool_call: [ToolCallEvent, ToolCallEventResult];
	tool_result: [ToolResultEvent, ToolResultEventResult];
	context: [ContextEvent, ContextEventResult];
	turn_end: [TurnEndEvent, undefined];
	agent_end: [AgentEndEvent, undefined];
	tool_approval_requested: [ToolApprovalRequestedEvent, undefined];
	tool_approval_resolved: [ToolApprovalResolvedEvent, undefined];
}

export type ExtensionEventName = keyof ExtensionEventMap;
