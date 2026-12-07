/**
 * Async event stream with a settled final result.
 *
 * Design adapted from oh-my-pi (omp) packages/ai EventStream — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import type { AssistantMessage, AssistantMessageEvent, AssistantMessageEventStream } from "../types.ts";

export interface EventStreamIterator<T> extends AsyncIterableIterator<T> {
	next(): Promise<IteratorResult<T>>;
	return(value?: unknown): Promise<IteratorResult<T>>;
	throw(err?: unknown): Promise<IteratorResult<T>>;
	[Symbol.asyncIterator](): EventStreamIterator<T>;
}

interface Waiter<T> {
	resolve: (value: IteratorResult<T>) => void;
	reject: (err: unknown) => void;
}

function createAbortError(reason?: unknown): unknown {
	if (reason !== undefined) return reason;
	const err = new Error("Stream aborted");
	err.name = "AbortError";
	return err;
}

export class EventStream<T, R = T> implements AsyncIterable<T> {
	queue: T[] = [];
	#queueHead = 0;
	waiting: Array<Waiter<T>> = [];
	done = false;
	resultSettled = false;
	#failed = false;
	#aborted = false;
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

	get failed(): boolean {
		return this.#failed;
	}

	get aborted(): boolean {
		return this.#aborted;
	}

	#hasQueued(): boolean {
		return this.#queueHead < this.queue.length;
	}

	#shiftQueue(): T | undefined {
		if (this.#queueHead >= this.queue.length) return undefined;
		const value = this.queue[this.#queueHead] as T;
		// Clear consumed slot so references can be GC'd prior to compaction.
		this.queue[this.#queueHead] = undefined as unknown as T;
		this.#queueHead++;
		if (this.#queueHead >= this.queue.length) {
			this.queue.length = 0;
			this.#queueHead = 0;
		} else if (this.#queueHead > 64 && this.#queueHead * 2 > this.queue.length) {
			this.queue = this.queue.slice(this.#queueHead);
			this.#queueHead = 0;
		}
		return value;
	}

	#drainQueueToWaiters(): void {
		while (this.#hasQueued() && this.waiting.length > 0) {
			const waiter = this.waiting.shift()!;
			const value = this.#shiftQueue() as T;
			waiter.resolve({ value, done: false });
		}
	}

	#flushWaitersDone(): void {
		while (this.waiting.length > 0) {
			const waiter = this.waiting.shift()!;
			waiter.resolve({ value: undefined as unknown as T, done: true });
		}
	}

	#flushWaitersError(err: unknown): void {
		while (this.waiting.length > 0) {
			const waiter = this.waiting.shift()!;
			waiter.reject(err);
		}
	}

	push(event: T): void {
		if (this.done) return;

		let completed = false;
		let extracted: R | undefined;
		try {
			completed = Boolean(this.isComplete(event));
			if (completed) {
				extracted = this.extractResult(event);
			}
		} catch (err) {
			this.fail(err);
			return;
		}

		// Guard against re-entrant end()/fail()/abort() inside callbacks.
		if (this.done) return;

		if (completed) {
			this.done = true;
			if (!this.resultSettled) {
				this.resultSettled = true;
				this.resolveFinalResult(extracted as R);
			}
		}

		if (this.#hasQueued()) {
			this.queue.push(event);
			this.#drainQueueToWaiters();
		} else {
			const waiter = this.waiting.shift();
			if (waiter) {
				waiter.resolve({ value: event, done: false });
			} else {
				this.queue.push(event);
			}
		}

		if (this.done) {
			this.#flushWaitersDone();
		}
	}

	end(result?: R): void {
		if (this.done) return;
		this.done = true;
		if (!this.resultSettled) {
			this.resultSettled = true;
			if (result !== undefined) {
				this.resolveFinalResult(result);
			} else {
				this.rejectFinalResult(new Error("Stream ended without a final result"));
			}
		}
		this.#flushWaitersDone();
	}

	fail(err: unknown): void {
		if (this.done) return;
		this.done = true;
		this.#failed = true;
		this.#error = err;
		if (!this.resultSettled) {
			this.resultSettled = true;
			this.rejectFinalResult(err);
		}
		this.#flushWaitersError(err);
	}

	abort(reason?: unknown): void {
		if (this.done) return;
		this.#aborted = true;
		this.fail(createAbortError(reason));
	}

	result(): Promise<R> {
		return this.finalResultPromise;
	}

	[Symbol.asyncIterator](): EventStreamIterator<T> {
		let closed = false;
		const ownWaiters = new Set<Waiter<T>>();

		const detachOwnWaiters = (): void => {
			if (ownWaiters.size === 0) return;
			const pending = [...ownWaiters];
			ownWaiters.clear();
			for (const waiter of pending) {
				const idx = this.waiting.indexOf(waiter);
				if (idx !== -1) this.waiting.splice(idx, 1);
				waiter.resolve({ value: undefined as unknown as T, done: true });
			}
		};

		const iterator: EventStreamIterator<T> = {
			next: (): Promise<IteratorResult<T>> => {
				if (closed) {
					return Promise.resolve({ value: undefined as unknown as T, done: true });
				}
				if (this.#hasQueued()) {
					const value = this.#shiftQueue() as T;
					return Promise.resolve({ value, done: false });
				}
				if (this.done) {
					closed = true;
					if (this.#failed) {
						return Promise.reject(this.#error);
					}
					return Promise.resolve({ value: undefined as unknown as T, done: true });
				}
				return new Promise<IteratorResult<T>>((resolve, reject) => {
					const waiter: Waiter<T> = {
						resolve: (res) => {
							ownWaiters.delete(waiter);
							if (res.done) closed = true;
							resolve(res);
						},
						reject: (err) => {
							ownWaiters.delete(waiter);
							closed = true;
							reject(err);
						},
					};
					ownWaiters.add(waiter);
					this.waiting.push(waiter);
				});
			},
			return: (value?: unknown): Promise<IteratorResult<T>> => {
				closed = true;
				detachOwnWaiters();
				return Promise.resolve({ value: value as T, done: true });
			},
			throw: (err?: unknown): Promise<IteratorResult<T>> => {
				closed = true;
				detachOwnWaiters();
				return Promise.reject(err);
			},
			[Symbol.asyncIterator]() {
				return iterator;
			},
		};

		return iterator;
	}
}

export class AssistantMessageEventStreamImpl
	extends EventStream<AssistantMessageEvent, AssistantMessage>
	implements AssistantMessageEventStream
{
	constructor() {
		super(
			(event) => event != null && (event.type === "done" || event.type === "error"),
			(event) => {
				if (event.type === "done") return event.message;
				if (event.type === "error") return event.error;
				throw new Error("Incomplete assistant stream");
			},
		);
	}
}
