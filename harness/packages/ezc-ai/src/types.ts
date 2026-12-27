/**
 * ezc-ai message/stream types.
 *
 * Design adapted from oh-my-pi (omp) packages/ai — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import type { TSchema as TypeBoxSchema, Static as TypeBoxStatic } from "@sinclair/typebox";

export type Api = string;
export type Provider = string;

export interface TokenCost {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
}

export interface UsageCost extends TokenCost {
	total: number;
}

export interface Usage {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
	totalTokens: number;
	cost: UsageCost;
	/** How full the conversation is, when the agent behind the model keeps it and says so. */
	context?: { used: number; size: number };
}

export interface Model<TApi extends Api = Api> {
	id: string;
	name: string;
	api: TApi;
	provider: Provider;
	baseUrl: string;
	reasoning: boolean;
	input: Array<"text" | "image">;
	cost: TokenCost;
	contextWindow: number;
	maxTokens: number;
}

export type StopReason = "stop" | "length" | "toolUse" | "error" | "aborted";

export interface StopDetails {
	type: string;
	[key: string]: unknown;
}

export interface TextContent {
	type: "text";
	text: string;
	textSignature?: string;
}

export interface ThinkingContent {
	type: "thinking";
	thinking: string;
	thinkingSignature?: string;
}

/** Opaque reasoning the provider encrypted; replayed verbatim, never shown. */
export interface RedactedThinkingContent {
	type: "redactedThinking";
	data: string;
}

export interface ImageContent {
	type: "image";
	data: string;
	mimeType: string;
	detail?: "auto" | "low" | "high" | "original";
}

export interface ToolCall {
	type: "toolCall";
	id: string;
	name: string;
	arguments: Record<string, unknown>;
	thoughtSignature?: string;
	intent?: string;
}

export interface UserMessage {
	role: "user";
	content: string | Array<TextContent | ImageContent>;
	timestamp: number;
	synthetic?: boolean;
	steering?: boolean;
}

export interface AssistantMessage {
	role: "assistant";
	content: Array<TextContent | ThinkingContent | RedactedThinkingContent | ImageContent | ToolCall>;
	api: Api;
	provider: Provider;
	model: string;
	usage: Usage;
	stopReason: StopReason;
	stopDetails?: StopDetails | null;
	errorMessage?: string;
	timestamp: number;
	duration?: number;
	ttft?: number;
}

export interface ToolResultMessage<TDetails = unknown> {
	role: "toolResult";
	toolCallId: string;
	toolName: string;
	content: Array<TextContent | ImageContent>;
	details?: TDetails;
	isError: boolean;
	timestamp: number;
}

export type Message = UserMessage | AssistantMessage | ToolResultMessage;

export type TSchema = TypeBoxSchema | Record<string, unknown>;
export type Static<S> = S extends TypeBoxSchema ? TypeBoxStatic<S> : unknown;

export interface Tool<TParameters extends TSchema = TSchema> {
	name: string;
	description: string;
	parameters: TParameters;
	strict?: boolean;
}

export interface Context {
	systemPrompt?: string[];
	messages: Message[];
	tools?: Tool[];
}

export type AssistantMessageEvent =
	| { type: "start"; partial: AssistantMessage }
	| { type: "text_start"; contentIndex: number; partial: AssistantMessage }
	| { type: "text_delta"; contentIndex: number; delta: string; partial: AssistantMessage }
	| { type: "text_end"; contentIndex: number; content: string; partial: AssistantMessage }
	| { type: "thinking_start"; contentIndex: number; partial: AssistantMessage }
	| { type: "thinking_delta"; contentIndex: number; delta: string; partial: AssistantMessage }
	| { type: "thinking_end"; contentIndex: number; content: string; partial: AssistantMessage }
	| { type: "toolcall_start"; contentIndex: number; partial: AssistantMessage }
	| { type: "toolcall_delta"; contentIndex: number; delta: string; partial: AssistantMessage }
	| { type: "toolcall_end"; contentIndex: number; toolCall: ToolCall; partial: AssistantMessage }
	| {
			type: "done";
			reason: Extract<StopReason, "stop" | "length" | "toolUse">;
			message: AssistantMessage;
	  }
	| {
			type: "error";
			reason: Extract<StopReason, "aborted" | "error">;
			error: AssistantMessage;
	  };

/** Reasoning effort accepted by `streamSimple`/`completeSimple` (omp names). */
export type ThinkingLevel = "minimal" | "low" | "medium" | "high" | "xhigh";

/** Fetch signature adapters call; injectable so tests never touch the network. */
export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export interface StreamOptions {
	apiKey?: string;
	signal?: AbortSignal;
	sessionId?: string;
	temperature?: number;
	maxTokens?: number;
	headers?: Record<string, string>;
	/** Transient-HTTP retries before any content streams (omp default 2). */
	maxRetries?: number;
	fetch?: FetchLike;
}

export interface SimpleStreamOptions extends StreamOptions {
	reasoning?: string;
	[key: string]: unknown;
}

export type StreamFn = (
	model: Model,
	context: Context,
	options?: SimpleStreamOptions,
) => AssistantMessageEventStream | Promise<AssistantMessageEventStream>;

export interface AssistantMessageEventStream extends AsyncIterable<AssistantMessageEvent> {
	result(): Promise<AssistantMessage>;
}

export function emptyUsage(): Usage {
	return {
		input: 0,
		output: 0,
		cacheRead: 0,
		cacheWrite: 0,
		totalTokens: 0,
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
	};
}
