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

function stableJson(value: unknown): string {
	if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
	if (value === null || typeof value !== "object") return JSON.stringify(value) ?? "null";
	const keys = Object.keys(value as object).sort();
	return `{${keys.map(k => `${JSON.stringify(k)}:${stableJson((value as Record<string, unknown>)[k])}`).join(",")}}`;
}

function clip(text: string, max: number): string {
	const oneLine = text.split(/\s+/).filter(Boolean).join(" ");
	return oneLine.length <= max ? oneLine : `${oneLine.slice(0, max)}…`;
}

/** Tracks the fingerprint of each turn's tool calls and counts consecutive repeats. */
export class ToolCallLoopGuard {
	readonly #threshold: number;
	readonly #exempt: Set<string>;
	#previous: string | undefined;
	#streak = 0;

	constructor(options: ToolCallLoopGuardOptions) {
		this.#threshold = Math.max(1, Math.floor(options.threshold));
		this.#exempt = new Set(options.exemptTools);
	}

	recordTurn(message: AssistantMessage, toolResults: readonly ToolResultMessage[]): RepeatedToolCallDetection | null {
		const calls = message.content.filter((block): block is ToolCall => block.type === "toolCall");
		const counted = calls.filter(call => !this.#exempt.has(call.name));
		if (counted.length === 0) {
			this.#previous = undefined;
			this.#streak = 0;
			return null;
		}
		const fingerprint = stableJson(counted.map(call => [call.name, call.arguments]));
		this.#streak = fingerprint === this.#previous ? this.#streak + 1 : 1;
		this.#previous = fingerprint;
		if (this.#streak < this.#threshold) return null;
		const first = counted[0]!;
		const result = toolResults.find(r => r.toolCallId === first.id);
		const resultText = result ? result.content.map(c => (c.type === "text" ? c.text : "")).join(" ") : "";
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
	};
}
