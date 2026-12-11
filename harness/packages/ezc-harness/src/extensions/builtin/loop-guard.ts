/**
 * Loop guard: identical tool calls in consecutive turns get one corrective
 * steer, then the run stops.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent session/tool-call-loop-redirect + packages/ai tool-call-loop-guard — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import type { AssistantMessage, ToolCall, ToolResultMessage } from "@ezcross/ezc-ai";
import type { ExtensionFactory } from "../types.ts";

export interface ToolCallLoopGuardOptions {
	threshold: number;
	exemptTools: readonly string[];
}

export interface RepeatedToolCallDetection {
	kind: "repeated_tool_call";
	toolName: string;
	count: number;
	argumentsSummary: string;
	resultSummary: string;
}

function sliceSafe(text: string, max: number): string {
	if (text.length <= max) return text;
	if (max <= 0) return "";
	const last = text.charCodeAt(max - 1);
	const end = last >= 0xd800 && last <= 0xdbff ? max - 1 : max;
	return text.slice(0, end);
}

function stableJson(value: unknown, ancestors: Set<object> = new Set()): string {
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
			return `[${obj.map(item => stableJson(item, ancestors)).join(",")}]`;
		}
		if (obj instanceof Date) {
			return `Date(${Number.isNaN(obj.getTime()) ? "Invalid" : obj.toISOString()})`;
		}
		if (obj instanceof RegExp) {
			return `RegExp(${obj.toString()})`;
		}
		if (obj instanceof Set) {
			return `Set([${[...obj].map(item => stableJson(item, ancestors)).sort().join(",")}])`;
		}
		if (obj instanceof Map) {
			const entries = [...obj.entries()]
				.map(([k, v]) => `[${stableJson(k, ancestors)},${stableJson(v, ancestors)}]`)
				.sort();
			return `Map([${entries.join(",")}])`;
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
			return `${JSON.stringify(key)}:${stableJson(prop, ancestors)}`;
		});
		return `{${pairs.join(",")}}`;
	} finally {
		ancestors.delete(obj);
	}
}

function clip(text: string, max: number): string {
	const oneLine = text.split(/\s+/).filter(Boolean).join(" ");
	return oneLine.length <= max ? oneLine : `${sliceSafe(oneLine, max)}…`;
}

function normalizeThreshold(value: unknown, fallback = 3): number {
	if (typeof value !== "number" || Number.isNaN(value) || value === Number.POSITIVE_INFINITY) return fallback;
	if (value === Number.NEGATIVE_INFINITY || value <= 0) return 1;
	return Math.max(1, Math.floor(value));
}

/** Tracks the fingerprint of each turn's tool calls and counts consecutive repeats. */
export class ToolCallLoopGuard {
	readonly #threshold: number;
	readonly #exempt: Set<string>;
	#previous: string | undefined;
	#streak = 0;

	constructor(options: ToolCallLoopGuardOptions) {
		this.#threshold = normalizeThreshold(options?.threshold, 3);
		this.#exempt = new Set(Array.isArray(options?.exemptTools) ? options.exemptTools.filter((t): t is string => typeof t === "string") : []);
	}

	reset(): void {
		this.#previous = undefined;
		this.#streak = 0;
	}

	recordTurn(message: AssistantMessage, toolResults: readonly ToolResultMessage[]): RepeatedToolCallDetection | null {
		const content = Array.isArray(message?.content) ? message.content : [];
		const calls = content.filter((block): block is ToolCall => Boolean(block) && block.type === "toolCall");
		const counted = calls.filter(call => !this.#exempt.has(call.name));
		if (counted.length === 0) {
			this.reset();
			return null;
		}
		const fingerprint = stableJson(counted.map(call => [call.name, call.arguments]));
		this.#streak = fingerprint === this.#previous ? this.#streak + 1 : 1;
		this.#previous = fingerprint;
		if (this.#streak < this.#threshold) return null;
		const first = counted[0]!;
		const results: readonly ToolResultMessage[] = Array.isArray(toolResults) ? toolResults : [];
		const result = results.find(r => r && r.toolCallId === first.id);
		const resultText =
			result && Array.isArray(result.content)
				? result.content.map(c => (c && c.type === "text" && typeof c.text === "string" ? c.text : "")).join(" ")
				: "";
		return {
			kind: "repeated_tool_call",
			toolName: first.name,
			count: this.#streak,
			argumentsSummary: clip(stableJson(first.arguments), 400),
			resultSummary: clip(resultText, 200),
		};
	}
}

export function loopRedirectText(detection: RepeatedToolCallDetection): string {
	return [
		`You called ${detection.toolName} ${detection.count} times in a row with identical arguments ${detection.argumentsSummary}.`,
		detection.resultSummary ? `It returned: ${detection.resultSummary}` : "",
		"Do not repeat it. Change the arguments, use another tool, ask the user, or answer with what you already have.",
	]
		.filter(Boolean)
		.join("\n");
}

/** Threshold 3 (omp default): first detection steers, a further repeat stops the run with reason `loop`. */
export function loopGuardExtension(options: Partial<ToolCallLoopGuardOptions> = {}): ExtensionFactory {
	return pi => {
		const guard = new ToolCallLoopGuard({ threshold: options.threshold ?? 3, exemptTools: options.exemptTools ?? [] });
		let redirected = false;
		pi.on("turn_end", (event, ctx) => {
			const hit = guard.recordTurn(event.message, event.toolResults);
			if (!hit) {
				redirected = false;
				return;
			}
			if (redirected) {
				pi.appendEntry("tool_call_loop_stop", hit);
				ctx.stop("loop");
				return;
			}
			redirected = true;
			pi.appendEntry("tool_call_loop_redirect", hit);
			pi.sendMessage(loopRedirectText(hit), { deliverAs: "steer" });
		});
		pi.on("agent_end", () => {
			guard.reset();
			redirected = false;
		});
	};
}
