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
