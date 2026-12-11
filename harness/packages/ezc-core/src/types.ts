/**
 * ezc-core agent types.
 *
 * Design adapted from oh-my-pi (omp) packages/agent — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-core; no omp source copied verbatim.
 */

import type {
	AssistantMessage,
	AssistantMessageEvent,
	Context,
	ImageContent,
	Message,
	Model,
	SimpleStreamOptions,
	Static,
	StreamFn,
	TextContent,
	Tool,
	ToolCall,
	ToolResultMessage,
	TSchema,
} from "@ezcross/ezc-ai";

import type {
	ApprovalDecision,
	ApprovalHandler,
	CoreApprovalMode,
	CoreApprovalPolicy,
	CoreApprovalRule,
	ToolApprovalAuditRecord,
	ToolApprovalOutcome,
	ToolApprovalRequest,
	ToolApprovalResolution,
} from "./approval-policy.ts";

export type {
	StreamFn,
	ApprovalDecision,
	ApprovalHandler,
	CoreApprovalMode,
	CoreApprovalPolicy,
	CoreApprovalRule,
	ToolApprovalAuditRecord,
	ToolApprovalOutcome,
	ToolApprovalRequest,
	ToolApprovalResolution,
};

export type AgentToolCall = Extract<AssistantMessage["content"][number], { type: "toolCall" }>;

export interface AgentPreModelCallStop {
	stop: true;
	reason?: string;
}

export type AgentPreModelCallResult = AgentPreModelCallStop | undefined;

export type AgentBeforeModelCall = (
	context: Context,
	signal?: AbortSignal,
) => AgentPreModelCallResult | void | Promise<AgentPreModelCallResult | void>;

export interface AgentTurnEndContext {
	message: AgentMessage;
	toolResults: ToolResultMessage[];
	additionalMessages?: AgentMessage[];
	willContinue?: boolean;
}

export interface BeforeToolCallResult {
	block?: boolean;
	reason?: string;
	args?: Record<string, unknown>;
}

export interface AfterToolCallResult {
	content?: Array<TextContent | ImageContent>;
	details?: unknown;
	isError?: boolean;
}

export interface BeforeToolCallContext {
	assistantMessage: AssistantMessage;
	toolCall: AgentToolCall;
	tool: AgentTool;
	args: Record<string, unknown>;
	context: AgentContext;
}

export interface AfterToolCallContext {
	assistantMessage: AssistantMessage;
	toolCall: AgentToolCall;
	args: Record<string, unknown>;
	result: AgentToolResult;
	isError: boolean;
	context: AgentContext;
}

export interface ToolCallContext {
	toolCallId: string;
	toolName: string;
	index: number;
	total: number;
}

export interface AgentToolContext {
	toolCall?: ToolCallContext;
}

export interface AgentLoopConfig extends SimpleStreamOptions {
	model: Model;
	sessionId?: string;
	convertToLlm: (messages: AgentMessage[]) => Message[] | Promise<Message[]>;
	transformContext?: (messages: AgentMessage[], signal?: AbortSignal) => Promise<AgentMessage[]>;
	transformProviderContext?: (context: Context, model: Model) => Context | Promise<Context>;
	getApiKey?: (model: Model) => Promise<string | undefined> | string | undefined;
	getSteeringMessages?: (signal?: AbortSignal) => Promise<AgentMessage[]>;
	getFollowUpMessages?: (signal?: AbortSignal) => Promise<AgentMessage[]>;
	transformToolCallArguments?: (args: Record<string, unknown>, toolName: string) => Record<string, unknown>;
	getModel?: () => Model;
	syncContextBeforeModelCall?: (context: AgentContext, signal?: AbortSignal) => void | Promise<void>;
	beforeModelCall?: AgentBeforeModelCall;
	beforeToolCall?: (
		context: BeforeToolCallContext,
		signal?: AbortSignal,
	) => Promise<BeforeToolCallResult | undefined> | BeforeToolCallResult | undefined;
	afterToolCall?: (
		context: AfterToolCallContext,
		signal?: AbortSignal,
	) => Promise<AfterToolCallResult | undefined | void> | AfterToolCallResult | undefined | void;
	onTurnEnd?: (
		messages: AgentMessage[],
		signal?: AbortSignal,
		context?: AgentTurnEndContext,
	) => Promise<void> | void;
	approvalPolicy?: CoreApprovalPolicy;
	requestApproval?: ApprovalHandler;
	onApprovalDecision?: (record: ToolApprovalAuditRecord) => void;
}

export interface CustomAgentMessages {}

export type AgentMessage = Message | CustomAgentMessages[keyof CustomAgentMessages];

export interface AgentState {
	systemPrompt: string[];
	model: Model;
	tools: AgentTool[];
	messages: AgentMessage[];
	isStreaming: boolean;
	streamMessage: AgentMessage | null;
	pendingToolCalls: Set<string>;
	error?: string;
}

export interface AgentToolResult<T = unknown> {
	content: Array<TextContent | ImageContent>;
	details?: T;
	isError?: boolean;
}

export type AgentToolUpdateCallback<T = unknown> = (partialResult: AgentToolResult<T>) => void;

export type AgentToolExecFn<TParameters extends TSchema = TSchema, TDetails = unknown> = (
	this: AgentTool<TParameters, TDetails>,
	toolCallId: string,
	params: Static<TParameters>,
	signal?: AbortSignal,
	onUpdate?: AgentToolUpdateCallback<TDetails>,
	context?: AgentToolContext,
) => Promise<AgentToolResult<TDetails>>;

export interface AgentTool<TParameters extends TSchema = TSchema, TDetails = unknown> extends Tool<TParameters> {
	label: string;
	execute: AgentToolExecFn<TParameters, TDetails>;
}

export interface AgentContext {
	systemPrompt: string[];
	messages: AgentMessage[];
	tools?: AgentTool[];
}

export type AgentEvent =
	| { type: "agent_start" }
	| { type: "agent_end"; messages: AgentMessage[] }
	| { type: "turn_start" }
	| { type: "turn_end"; message: AgentMessage; toolResults: ToolResultMessage[] }
	| { type: "message_start"; message: AgentMessage }
	| { type: "message_update"; message: AgentMessage; assistantMessageEvent: AssistantMessageEvent }
	| { type: "message_end"; message: AgentMessage }
	| { type: "tool_execution_start"; toolCallId: string; toolName: string; args: unknown; intent?: string }
	| {
			type: "tool_execution_update";
			toolCallId: string;
			toolName: string;
			args: unknown;
			partialResult: unknown;
	  }
	| {
			type: "tool_execution_end";
			toolCallId: string;
			toolName: string;
			result: unknown;
			isError?: boolean;
	  };

export type QueueMode = "all" | "one-at-a-time";

export interface AgentOptions {
	initialState?: Partial<
		Omit<AgentState, "isStreaming" | "streamMessage" | "pendingToolCalls" | "error">
	>;
	convertToLlm?: (messages: AgentMessage[]) => Message[] | Promise<Message[]>;
	transformContext?: (messages: AgentMessage[], signal?: AbortSignal) => Promise<AgentMessage[]>;
	streamFn?: StreamFn;
	getApiKey?: (model: Model) => Promise<string | undefined> | string | undefined;
	beforeToolCall?: AgentLoopConfig["beforeToolCall"];
	afterToolCall?: AgentLoopConfig["afterToolCall"];
	beforeModelCall?: AgentBeforeModelCall;
	onTurnEnd?: AgentLoopConfig["onTurnEnd"];
	transformToolCallArguments?: AgentLoopConfig["transformToolCallArguments"];
	syncContextBeforeModelCall?: AgentLoopConfig["syncContextBeforeModelCall"];
	getModel?: () => Model;
	sessionId?: string;
	steeringMode?: QueueMode;
	followUpMode?: QueueMode;
	approvalPolicy?: CoreApprovalPolicy;
	requestApproval?: ApprovalHandler;
	onApprovalDecision?: AgentLoopConfig["onApprovalDecision"];
}

export type { ToolCall, AssistantMessage, ToolResultMessage, Message, Model, Context };
