/**
 * Tool-result eviction: blanks results of re-derivable read tools once a
 * later identical call superseded them, before the transcript reaches the model.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent advisor/tool-result-eviction — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import type { ToolCall } from "@ezcross/ezc-ai";
import type { AgentMessage } from "@ezcross/ezc-core";
import type { EzcTool } from "../../tool.ts";
import type { ExtensionFactory } from "../types.ts";

export const EVICTED_PREFIX = "[evicted]";

function callKey(call: ToolCall): string {
	const keys = Object.keys(call.arguments).sort();
	return `${call.name}(${keys.map(k => `${k}=${JSON.stringify(call.arguments[k])}`).join(",")})`;
}

export interface ToolResultEvictionResult {
	messages: AgentMessage[];
	evicted: number;
}

/** Pure: returns a new array; evicted results are copies, originals stay intact (they are persisted). */
export function evictStaleToolResults(messages: AgentMessage[], tools: readonly EzcTool[]): ToolResultEvictionResult {
	const evictable = new Set(tools.filter(t => t.level === "read" && t.replay === "safe").map(t => t.name));
	const keyById = new Map<string, string>();
	for (const message of messages) {
		if (message.role !== "assistant") continue;
		for (const block of message.content) {
			if (block.type === "toolCall" && evictable.has(block.name)) keyById.set(block.id, callKey(block));
		}
	}
	const newestByKey = new Map<string, number>();
	messages.forEach((message, index) => {
		if (message.role !== "toolResult") return;
		const key = keyById.get(message.toolCallId);
		if (key !== undefined) newestByKey.set(key, index);
	});
	let evicted = 0;
	const out = messages.map((message, index) => {
		if (message.role !== "toolResult") return message;
		const key = keyById.get(message.toolCallId);
		if (key === undefined || newestByKey.get(key) === index) return message;
		evicted += 1;
		return {
			...message,
			content: [{ type: "text" as const, text: `${EVICTED_PREFIX} superseded by a later identical ${message.toolName} call` }],
		};
	});
	return { messages: evicted > 0 ? out : messages, evicted };
}

export function toolResultEvictionExtension(): ExtensionFactory {
	return pi => {
		pi.on("context", event => {
			const { messages, evicted } = evictStaleToolResults(event.messages, pi.getAllTools());
			return evicted > 0 ? { messages } : undefined;
		});
	};
}
