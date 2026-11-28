/**
 * Async event stream with a settled final result.
 *
 * Design adapted from oh-my-pi (omp) packages/ai EventStream — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import type { AssistantMessage, AssistantMessageEvent, AssistantMessageEventStream } from "../types.ts";

export class EventStream<T, R = T> implements AsyncIterable<T> {
	queue: T[] = [];
	#queueHead = 0;
	waiting: Array<{
		resolve: (value: IteratorResult<T>) => void;
		reject: (err: unknown) => void;
	}> = [];
	done = false;
	resultSettled = false;
	#failed = false;
	#error: unknown;
	finalResultPromise: Promise<R>;
	resolveFinalResult!: (result: R) => void;
	rejectFinalResult!: (err: unknown) => void;
	isComplete: (event: T) => boolean;
	extractResult: (event: T) => R;

	constructor(isComplete: (event: T) => boolean, extractResult: (event: T) => R) {
		this.finalResultPromise = new Promise<R>((resolve, reject) => {
			this.resolveFinalResult = resolve;
			this.rejectFinalResult = reject;
		});
		// Prevent unhandled rejection when nobody awaits result().
		this.finalResultPromise.catch(() => {});
		this.isComplete = isComplete;
		this.extractResult = extractResult;
	}

	push(event: T): void {
		if (this.done) return;

		if (this.isComplete(event)) {
			this.done = true;
			this.resultSettled = true;
			this.resolveFinalResult(this.extractResult(event));
		}

		const waiter = this.waiting.shift();
		if (waiter) {
			waiter.resolve({ value: event, done: false });
		} else {
			this.queue.push(event);
		}

		if (this.done) {
			while (this.waiting.length > 0) {
				const w = this.waiting.shift()!;
				w.resolve({ value: undefined as unknown as T, done: true });
			}
		}
	}

	end(result?: R): void {
		this.done = true;
		if (result !== undefined) {
			this.resultSettled = true;
			this.resolveFinalResult(result);
		} else if (!this.resultSettled) {
			this.resultSettled = true;
			this.rejectFinalResult(new Error("Stream ended without a final result"));
		}
		while (this.waiting.length > 0) {
			const waiter = this.waiting.shift()!;
			waiter.resolve({ value: undefined as unknown as T, done: true });
		}
	}

	fail(err: unknown): void {
		this.done = true;
		this.#failed = true;
		this.#error = err;
		if (!this.resultSettled) {
			this.resultSettled = true;
			this.rejectFinalResult(err);
		}
		while (this.waiting.length > 0) {
			const waiter = this.waiting.shift()!;
			waiter.reject(err);
		}
	}

	result(): Promise<R> {
		return this.finalResultPromise;
	}

	async *[Symbol.asyncIterator](): AsyncIterator<T> {
		while (true) {
			if (this.#queueHead < this.queue.length) {
				const value = this.queue[this.#queueHead++]!;
				// Compact consumed head periodically.
				if (this.#queueHead > 64 && this.#queueHead * 2 > this.queue.length) {
					this.queue = this.queue.slice(this.#queueHead);
					this.#queueHead = 0;
				}
				yield value;
				continue;
			}
			if (this.done) {
				if (this.#failed) throw this.#error;
				return;
			}
			const next = await new Promise<IteratorResult<T>>((resolve, reject) => {
				this.waiting.push({ resolve, reject });
			});
			if (next.done) {
				if (this.#failed) throw this.#error;
				return;
			}
			yield next.value;
		}
	}
}

export class AssistantMessageEventStreamImpl
	extends EventStream<AssistantMessageEvent, AssistantMessage>
	implements AssistantMessageEventStream
{
	constructor() {
		super(
			(event) => event.type === "done" || event.type === "error",
			(event) => {
				if (event.type === "done") return event.message;
				if (event.type === "error") return event.error;
				throw new Error("Incomplete assistant stream");
			},
		);
	}
}
