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

const MAX_RECORDED_ERRORS = 200;
const DEFAULT_FATAL_EVENTS: readonly ExtensionEventName[] = ["session_start"];

export interface ExtensionHookError {
	event: ExtensionEventName;
	handlerIndex: number;
	message: string;
	error: unknown;
}

export interface ExtensionRunnerOptions {
	/** Structured diagnostic callback invoked whenever a hook throws, rejects, or returns an invalid shape. */
	onError?: (info: ExtensionHookError) => void;
	/** Events whose handler failures abort execution by rethrowing (defaults to `["session_start"]`). */
	fatalEvents?: readonly ExtensionEventName[];
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function describeError(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

export class ExtensionRunner {
	readonly #handlers = new Map<ExtensionEventName, AnyHandler[]>();
	readonly #errors: ExtensionHookError[] = [];
	readonly #onError: ((info: ExtensionHookError) => void) | undefined;
	readonly #fatalEvents: ReadonlySet<ExtensionEventName>;

	constructor(options: ExtensionRunnerOptions = {}) {
		this.#onError = options.onError;
		this.#fatalEvents = new Set(options.fatalEvents ?? DEFAULT_FATAL_EVENTS);
	}

	add<K extends ExtensionEventName>(
		name: K,
		handler: ExtensionHandler<ExtensionEventMap[K][0], ExtensionEventMap[K][1]>,
	): void {
		if (typeof handler !== "function") {
			throw new TypeError(`Extension handler for "${name}" must be a function`);
		}
		const bucket = this.#handlers.get(name) ?? [];
		bucket.push(handler as AnyHandler);
		this.#handlers.set(name, bucket);
	}

	has(name: ExtensionEventName): boolean {
		return (this.#handlers.get(name)?.length ?? 0) > 0;
	}

	/** Recent hook errors recorded by this runner (bounded to 200 entries). */
	get errors(): readonly ExtensionHookError[] {
		return this.#errors;
	}

	clearErrors(): void {
		this.#errors.length = 0;
	}

	/** Fire-and-await every handler in registration order; isolates errors unless the event is fatal. */
	async notify<K extends ExtensionEventName>(name: K, event: ExtensionEventMap[K][0], ctx: ExtensionContext): Promise<void> {
		const handlers = [...(this.#handlers.get(name) ?? [])];
		for (let i = 0; i < handlers.length; i++) {
			const handler = handlers[i]!;
			try {
				await handler(event, ctx);
			} catch (error) {
				this.#recordError(name, i, error);
				if (this.#fatalEvents.has(name)) throw error;
			}
		}
	}

	/** First blocking handler wins; input replacements accumulate. Throwing hooks fail closed (block). */
	async toolCall(event: ToolCallEvent, ctx: ExtensionContext): Promise<ToolCallEventResult | undefined> {
		let input: Record<string, unknown> | undefined;
		const handlers = [...(this.#handlers.get("tool_call") ?? [])];
		for (let i = 0; i < handlers.length; i++) {
			const handler = handlers[i]!;
			let rawVerdict: unknown;
			try {
				rawVerdict = await handler({ ...event, input: input ?? event.input }, ctx);
			} catch (error) {
				const message = describeError(error);
				this.#recordError("tool_call", i, error);
				return { block: true, reason: `Extension hook failed for ${event.toolName}: ${message}` };
			}
			if (rawVerdict === undefined || rawVerdict === null) continue;
			if (!isPlainRecord(rawVerdict)) {
				this.#recordError("tool_call", i, new TypeError("tool_call handler returned a non-object verdict"));
				continue;
			}
			const verdict = rawVerdict as ToolCallEventResult;
			if (verdict.block === true) {
				const reason = typeof verdict.reason === "string" ? verdict.reason : undefined;
				return { block: true, reason };
			}
			if (verdict.block !== undefined && typeof verdict.block !== "boolean") {
				this.#recordError("tool_call", i, new TypeError("tool_call handler returned a non-boolean block flag"));
			}
			if (Object.hasOwn(rawVerdict, "input") && rawVerdict.input !== undefined) {
				if (isPlainRecord(rawVerdict.input)) {
					input = rawVerdict.input;
				} else {
					this.#recordError("tool_call", i, new TypeError("tool_call handler returned a non-object input replacement"));
				}
			}
		}
		return input ? { input } : undefined;
	}

	/** Each handler sees the content left by the previous one; throwing/invalid hooks are isolated. */
	async toolResult(event: ToolResultEvent, ctx: ExtensionContext): Promise<ToolResultEventResult | undefined> {
		let current = event;
		let changed = false;
		const handlers = [...(this.#handlers.get("tool_result") ?? [])];
		for (let i = 0; i < handlers.length; i++) {
			const handler = handlers[i]!;
			let rawPatch: unknown;
			try {
				rawPatch = await handler(current, ctx);
			} catch (error) {
				this.#recordError("tool_result", i, error);
				continue;
			}
			if (rawPatch === undefined || rawPatch === null) continue;
			if (!isPlainRecord(rawPatch)) {
				this.#recordError("tool_result", i, new TypeError("tool_result handler returned a non-object patch"));
				continue;
			}

			let nextContent = current.content;
			let nextDetails = current.details;
			let nextIsError = current.isError;
			let applied = false;

			if (Object.hasOwn(rawPatch, "content") && rawPatch.content !== undefined) {
				if (Array.isArray(rawPatch.content)) {
					nextContent = rawPatch.content as ToolResultEvent["content"];
					applied = true;
				} else {
					this.#recordError("tool_result", i, new TypeError("tool_result handler returned non-array content"));
				}
			}
			if (Object.hasOwn(rawPatch, "details") && rawPatch.details !== undefined) {
				nextDetails = rawPatch.details;
				applied = true;
			}
			if (Object.hasOwn(rawPatch, "isError") && rawPatch.isError !== undefined) {
				if (typeof rawPatch.isError === "boolean") {
					nextIsError = rawPatch.isError;
					applied = true;
				} else {
					this.#recordError("tool_result", i, new TypeError("tool_result handler returned non-boolean isError"));
				}
			}

			if (applied) {
				changed = true;
				current = {
					...current,
					content: nextContent,
					details: nextDetails,
					isError: nextIsError,
				};
			}
		}
		return changed ? { content: current.content, details: current.details, isError: current.isError } : undefined;
	}

	/** Context handlers chain in order; throwing or malformed hooks are isolated and skipped. */
	async context(messages: AgentMessage[], ctx: ExtensionContext): Promise<AgentMessage[]> {
		let current = messages;
		const handlers = [...(this.#handlers.get("context") ?? [])];
		for (let i = 0; i < handlers.length; i++) {
			const handler = handlers[i]!;
			let rawOut: unknown;
			try {
				rawOut = await handler({ type: "context", messages: current }, ctx);
			} catch (error) {
				this.#recordError("context", i, error);
				continue;
			}
			if (rawOut === undefined || rawOut === null) continue;
			if (!isPlainRecord(rawOut)) {
				this.#recordError("context", i, new TypeError("context handler returned a non-object result"));
				continue;
			}
			if (Object.hasOwn(rawOut, "messages") && rawOut.messages !== undefined) {
				if (Array.isArray(rawOut.messages)) {
					current = rawOut.messages as AgentMessage[];
				} else {
					this.#recordError("context", i, new TypeError("context handler returned non-array messages"));
				}
			}
		}
		return current;
	}

	#recordError(event: ExtensionEventName, handlerIndex: number, error: unknown): void {
		const info: ExtensionHookError = {
			event,
			handlerIndex,
			message: describeError(error),
			error,
		};
		if (this.#errors.length >= MAX_RECORDED_ERRORS) this.#errors.shift();
		this.#errors.push(info);
		if (!this.#onError) return;
		try {
			this.#onError(info);
		} catch (callbackError) {
			process.stderr.write(`[extension-runner] onError callback threw (${event}#${handlerIndex}): ${describeError(callbackError)}\n`);
		}
	}
}
