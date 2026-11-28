/**
 * Holds extension handlers and runs them per event with the chaining rules
 * each event needs.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent extensibility/extensions/runner — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import type { AgentMessage } from "@ezcross/ezc-core";
import type {
	ExtensionContext,
	ExtensionEventMap,
	ExtensionEventName,
	ExtensionHandler,
	ToolCallEvent,
	ToolCallEventResult,
	ToolResultEvent,
	ToolResultEventResult,
} from "./types.ts";

type AnyHandler = ExtensionHandler<unknown, unknown>;

export class ExtensionRunner {
	readonly #handlers = new Map<ExtensionEventName, AnyHandler[]>();

	add<K extends ExtensionEventName>(
		name: K,
		handler: ExtensionHandler<ExtensionEventMap[K][0], ExtensionEventMap[K][1]>,
	): void {
		const bucket = this.#handlers.get(name) ?? [];
		bucket.push(handler as AnyHandler);
		this.#handlers.set(name, bucket);
	}

	has(name: ExtensionEventName): boolean {
		return (this.#handlers.get(name)?.length ?? 0) > 0;
	}

	/** Fire-and-await every handler; results are ignored. */
	async notify<K extends ExtensionEventName>(name: K, event: ExtensionEventMap[K][0], ctx: ExtensionContext): Promise<void> {
		for (const handler of this.#handlers.get(name) ?? []) await handler(event, ctx);
	}

	/** First blocking handler wins; input replacements accumulate. */
	async toolCall(event: ToolCallEvent, ctx: ExtensionContext): Promise<ToolCallEventResult | undefined> {
		let input: Record<string, unknown> | undefined;
		for (const handler of this.#handlers.get("tool_call") ?? []) {
			const verdict = (await handler({ ...event, input: input ?? event.input }, ctx)) as ToolCallEventResult | undefined;
			if (!verdict) continue;
			if (verdict.block) return { block: true, reason: verdict.reason };
			if (verdict.input) input = verdict.input;
		}
		return input ? { input } : undefined;
	}

	/** Each handler sees the content left by the previous one. */
	async toolResult(event: ToolResultEvent, ctx: ExtensionContext): Promise<ToolResultEventResult | undefined> {
		let current = event;
		let changed = false;
		for (const handler of this.#handlers.get("tool_result") ?? []) {
			const patch = (await handler(current, ctx)) as ToolResultEventResult | undefined;
			if (!patch) continue;
			changed = true;
			current = {
				...current,
				content: patch.content ?? current.content,
				details: patch.details === undefined ? current.details : patch.details,
				isError: patch.isError ?? current.isError,
			};
		}
		return changed ? { content: current.content, details: current.details, isError: current.isError } : undefined;
	}

	async context(messages: AgentMessage[], ctx: ExtensionContext): Promise<AgentMessage[]> {
		let current = messages;
		for (const handler of this.#handlers.get("context") ?? []) {
			const out = (await handler({ type: "context", messages: current }, ctx)) as { messages?: AgentMessage[] } | undefined;
			if (out?.messages) current = out.messages;
		}
		return current;
	}
}
