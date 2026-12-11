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

function stableSerialize(value: unknown, ancestors: Set<object> = new Set()): string {
	if (value === null) return "null";
	switch (typeof value) {
		case "undefined":
			return "undefined";
		case "boolean":
			return value ? "true" : "false";
		case "number":
			if (Number.isNaN(value)) return "NaN";
			if (value === Number.POSITIVE_INFINITY) return "Infinity";
			if (value === Number.NEGATIVE_INFINITY) return "-Infinity";
			return JSON.stringify(value);
		case "string":
			return JSON.stringify(value);
		case "bigint":
			return `${value}n`;
		case "symbol":
			return `Symbol(${String(value.description ?? "")})`;
		case "function":
			return `[Function:${value.name || "anonymous"}]`;
		case "object":
			break;
	}
	const obj = value as object;
	if (ancestors.has(obj)) return "<circular>";
	ancestors.add(obj);
	try {
		if (Array.isArray(obj)) {
			return `[${obj.map(item => stableSerialize(item, ancestors)).join(",")}]`;
		}
		if (obj instanceof Date) {
			return `Date(${Number.isNaN(obj.getTime()) ? "Invalid" : obj.toISOString()})`;
		}
		if (obj instanceof RegExp) {
			return `RegExp(${obj.toString()})`;
		}
		const keys = Object.keys(obj).sort();
		const pairs = keys.map(key => {
			let prop: unknown;
			try {
				const descriptor = Object.getOwnPropertyDescriptor(obj, key);
				prop = descriptor && "value" in descriptor ? descriptor.value : (obj as Record<string, unknown>)[key];
			} catch {
				return `${JSON.stringify(key)}:<unreadable>`;
			}
			return `${JSON.stringify(key)}:${stableSerialize(prop, ancestors)}`;
		});
		return `{${pairs.join(",")}}`;
	} finally {
		ancestors.delete(obj);
	}
}

function callKey(call: ToolCall): string {
	return `${JSON.stringify(call.name)}:${stableSerialize(call.arguments ?? {})}`;
}

export interface ToolResultEvictionResult {
	messages: AgentMessage[];
	evicted: number;
}

/** Pure: returns a new array; evicted results are copies, originals stay intact (they are persisted). */
export function evictStaleToolResults(messages: AgentMessage[], tools: readonly EzcTool[]): ToolResultEvictionResult {
	if (!Array.isArray(messages) || messages.length === 0) return { messages: Array.isArray(messages) ? messages : [], evicted: 0 };
	const safeTools = Array.isArray(tools) ? tools : [];
	const evictable = new Set(
		safeTools
			.filter(t => Boolean(t) && t.level === "read" && t.replay === "safe" && typeof t.name === "string")
			.map(t => t.name),
	);
	if (evictable.size === 0) return { messages, evicted: 0 };

	const callById = new Map<string, { name: string; key: string }>();
	for (const message of messages) {
		if (!message || message.role !== "assistant" || !Array.isArray(message.content)) continue;
		for (const block of message.content) {
			if (block && block.type === "toolCall" && typeof block.id === "string" && block.id.length > 0 && evictable.has(block.name)) {
				callById.set(block.id, { name: block.name, key: callKey(block) });
			}
		}
	}

	// Only a non-error result supersedes earlier results for the same call; a transient failure must not destroy valid data.
	const newestValidByKey = new Map<string, number>();
	messages.forEach((message, index) => {
		if (!message || message.role !== "toolResult" || message.isError === true) return;
		const entry = callById.get(message.toolCallId);
		if (entry && entry.name === message.toolName) newestValidByKey.set(entry.key, index);
	});

	let evicted = 0;
	const out = messages.map((message, index) => {
		if (!message || message.role !== "toolResult") return message;
		const entry = callById.get(message.toolCallId);
		if (!entry || entry.name !== message.toolName) return message;
		const newestValid = newestValidByKey.get(entry.key);
		if (newestValid === undefined || index >= newestValid) return message;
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
