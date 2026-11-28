/**
 * OpenAI Chat Completions wire shapes (request params + streamed chunks), SDK-free.
 *
 * Design adapted from oh-my-pi (omp) packages/ai providers/openai-chat-wire.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Only the
 * subset this adapter sends or reads is modelled; every response field is
 * optional because OpenAI-compatible servers (Ollama, vLLM, LM Studio) omit
 * or null fields the OpenAI contract guarantees.
 */

export type ChatTextPart = { type: "text"; text: string };

export type ChatImagePart = { type: "image_url"; image_url: { url: string; detail?: "auto" | "low" | "high" } };

export type ChatContentPart = ChatTextPart | ChatImagePart;

export type ChatToolCallParam = {
	id: string;
	type: "function";
	function: { name: string; arguments: string };
};

export type ChatMessageParam =
	| { role: "system" | "developer"; content: string }
	| { role: "user"; content: string | ChatContentPart[] }
	| { role: "assistant"; content: string | null; tool_calls?: ChatToolCallParam[] }
	| { role: "tool"; tool_call_id: string; content: string };

export type ChatToolParam = {
	type: "function";
	function: { name: string; description: string; parameters: Record<string, unknown>; strict?: boolean };
};

export type ReasoningEffort = "minimal" | "low" | "medium" | "high";

export type ChatCompletionCreateParamsStreaming = {
	model: string;
	messages: ChatMessageParam[];
	stream: true;
	stream_options: { include_usage: true };
	tools?: ChatToolParam[];
	temperature?: number;
	/** Hosted OpenAI rejects `max_tokens` on newer models; compatible servers still expect it. */
	max_tokens?: number;
	max_completion_tokens?: number;
	reasoning_effort?: ReasoningEffort;
	store?: false;
};

export type ChatCompletionUsage = {
	prompt_tokens?: number | null;
	completion_tokens?: number | null;
	total_tokens?: number | null;
	prompt_tokens_details?: { cached_tokens?: number | null } | null;
	completion_tokens_details?: { reasoning_tokens?: number | null } | null;
};

export type ChunkToolCallDelta = {
	index?: number;
	id?: string | null;
	type?: "function";
	function?: { name?: string | null; arguments?: string | null };
};

export type ChunkChoice = {
	index?: number;
	delta?: {
		role?: string;
		content?: string | null;
		/** llama.cpp / DeepSeek-style reasoning channel. */
		reasoning_content?: string | null;
		/** Ollama / OpenRouter-style reasoning channel. */
		reasoning?: string | null;
		tool_calls?: ChunkToolCallDelta[] | null;
	} | null;
	finish_reason?: string | null;
};

/** In-band error object some servers stream instead of failing the HTTP request. */
export type ChunkError = { message?: string; type?: string | null; code?: string | number | null };

export type ChatCompletionChunk = {
	id?: string;
	model?: string;
	choices?: ChunkChoice[];
	usage?: ChatCompletionUsage | null;
	error?: ChunkError;
};
