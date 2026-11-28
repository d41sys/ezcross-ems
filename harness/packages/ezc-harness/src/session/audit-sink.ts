/**
 * Audit sink: mirrors the local session log to the backend (architecture §7.4).
 *
 * State is one cursor, `ackedSeq`. The in-memory log and the JSONL file are the buffer, so
 * nothing is queued twice and a process restart resends the backlog after a summary read.
 * The sink never throws into the run (fail-open): every failure ends in `degraded` plus a
 * jittered retry, and forced flushes are capped by a timeout.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent session/session-storage (latched,
 * non-throwing writer errors; flush/drain on close) — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import { type AppendEntriesResult, type BackendClient, BackendError } from "../ems/backend.ts";
import type { SessionEntry, SessionLog } from "./session-log.ts";

export type AuditState = "ok" | "degraded";

export interface AuditStatus {
	state: AuditState;
	/** Entries in the local log the backend has not acknowledged. */
	pending: number;
	/** Entries the backend refused for good (422 and similar) and the sink moved past. */
	skipped: number;
	lastError?: string;
}

export interface AuditSink {
	/** Start mirroring `log`: reconcile with the backend, then send the backlog and every later entry. */
	attach(log: SessionLog): void;
	/** Send what is pending now. Resolves within `timeoutMs` (default 3000) and never rejects. */
	flush(options?: { timeoutMs?: number }): Promise<void>;
	status(): AuditStatus;
	/** Called on `ok` ↔ `degraded` transitions only. */
	subscribe(listener: (status: AuditStatus) => void): () => void;
	/** Final flush (same cap), then stop. Never rejects. */
	close(options?: { timeoutMs?: number }): Promise<void>;
}

/** The two backend routes the sink uses. */
export type AuditSinkClient = Pick<BackendClient, "appendSessionEntries" | "getSessionSummary">;

export interface AuditSinkOptions {
	client: AuditSinkClient;
	/** Wait after the last append before sending (default 300 ms). */
	debounceMs?: number;
	/** Retry delay bounds (defaults 1 s and 60 s); the delay doubles per consecutive failure. */
	backoffMinMs?: number;
	backoffMaxMs?: number;
	/** Per-request cap so a hung backend cannot stall the cursor (default 15 s). */
	requestTimeoutMs?: number;
	/** Jitter source in [0, 1) (tests inject a constant). */
	random?: () => number;
}

export const MAX_BATCH_ENTRIES = 100;
/** Soft cap on one batch's serialized size; a single larger entry still goes alone. */
const MAX_BATCH_BYTES = 2 * 1024 * 1024;
export const MAX_STRING_CHARS = 100_000;
export const FLUSH_TIMEOUT_MS = 3000;
/** The backend rejected the entry itself; retrying cannot help, so the sink moves past it. */
const POISON_STATUSES = new Set([400, 413, 422]);

const SECRET_PATTERNS: RegExp[] = [/sk-ant-[\w-]+/g, /sk-[\w-]{20,}/g, /Bearer\s+\S+/gi, /eyJ[\w-]+\.[\w-]+\.[\w-]+/g];

/**
 * Copy of `entry` that is safe to leave the machine: secrets redacted, image data dropped,
 * oversized strings cut. The local log is never touched.
 */
export function sanitizeEntry(entry: SessionEntry): unknown {
	const json = JSON.stringify(entry, (_key, value: unknown) => {
		if (typeof value === "string") return sanitizeString(value);
		if (isImageBlock(value)) return { type: "image", omitted: true, mimeType: value.mimeType };
		return value;
	});
	return JSON.parse(json) as unknown;
}

function isImageBlock(value: unknown): value is { type: "image"; data: string; mimeType?: string } {
	if (typeof value !== "object" || value === null) return false;
	const block = value as { type?: unknown; data?: unknown };
	return block.type === "image" && typeof block.data === "string";
}

function sanitizeString(text: string): string {
	let out = text;
	for (const pattern of SECRET_PATTERNS) out = out.replace(pattern, "[redacted]");
	if (out.length > MAX_STRING_CHARS) {
		out = `${out.slice(0, MAX_STRING_CHARS)}…[truncated ${out.length - MAX_STRING_CHARS} chars]`;
	}
	return out;
}

function describe(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

export function createBackendAuditSink(options: AuditSinkOptions): AuditSink {
	return new BackendAuditSink(options);
}

class BackendAuditSink implements AuditSink {
	readonly #client: AuditSinkClient;
	readonly #debounceMs: number;
	readonly #backoffMinMs: number;
	readonly #backoffMaxMs: number;
	readonly #requestTimeoutMs: number;
	readonly #random: () => number;
	readonly #listeners = new Set<(status: AuditStatus) => void>();
	#log: SessionLog | undefined;
	#unsubscribeLog: (() => void) | undefined;
	#ackedSeq = 0;
	#reconciled = false;
	#state: AuditState = "ok";
	#lastError: string | undefined;
	#skipped = 0;
	#failures = 0;
	#halted = false;
	#closed = false;
	#timer: ReturnType<typeof setTimeout> | undefined;
	#inflight: Promise<void> | undefined;

	constructor(options: AuditSinkOptions) {
		this.#client = options.client;
		this.#debounceMs = options.debounceMs ?? 300;
		this.#backoffMinMs = options.backoffMinMs ?? 1000;
		this.#backoffMaxMs = options.backoffMaxMs ?? 60_000;
		this.#requestTimeoutMs = options.requestTimeoutMs ?? 15_000;
		this.#random = options.random ?? Math.random;
	}

	attach(log: SessionLog): void {
		if (this.#log) return;
		this.#log = log;
		this.#unsubscribeLog = log.onAppend(() => this.#schedule(this.#debounceMs));
		this.#schedule(0);
	}

	status(): AuditStatus {
		const status: AuditStatus = {
			state: this.#state,
			pending: Math.max(0, (this.#log?.entries.length ?? 0) - this.#ackedSeq),
			skipped: this.#skipped,
		};
		if (this.#lastError !== undefined) status.lastError = this.#lastError;
		return status;
	}

	subscribe(listener: (status: AuditStatus) => void): () => void {
		this.#listeners.add(listener);
		return () => this.#listeners.delete(listener);
	}

	async flush(options: { timeoutMs?: number } = {}): Promise<void> {
		if (!this.#log || this.#halted) return;
		this.#clearTimer();
		const timeoutMs = options.timeoutMs ?? FLUSH_TIMEOUT_MS;
		const { promise: expired, resolve } = Promise.withResolvers<void>();
		const timeout = setTimeout(resolve, timeoutMs);
		try {
			await Promise.race([this.#ensureDrain(), expired]);
		} catch {
			// #drain never rejects; belt and braces for the fail-open contract
		} finally {
			clearTimeout(timeout);
		}
	}

	async close(options: { timeoutMs?: number } = {}): Promise<void> {
		if (this.#closed) return;
		await this.flush(options);
		this.#closed = true;
		this.#clearTimer();
		this.#unsubscribeLog?.();
		this.#unsubscribeLog = undefined;
	}

	#schedule(delayMs: number): void {
		if (this.#closed || this.#halted || this.#timer || this.#inflight) return;
		this.#timer = setTimeout(() => {
			this.#timer = undefined;
			void this.#ensureDrain();
		}, delayMs);
		this.#timer.unref?.();
	}

	#clearTimer(): void {
		clearTimeout(this.#timer);
		this.#timer = undefined;
	}

	#ensureDrain(): Promise<void> {
		this.#inflight ??= this.#drain();
		return this.#inflight;
	}

	/** Reconcile once, then send until the cursor reaches the end of the log. Never rejects. */
	async #drain(): Promise<void> {
		try {
			await this.#run();
		} catch (error) {
			this.#fail(describe(error));
		} finally {
			this.#inflight = undefined;
			if (this.#state === "degraded") this.#schedule(this.#retryDelay());
			// An append may land between #run's last length check and here (microtask gap).
			else if ((this.#log?.entries.length ?? 0) > this.#ackedSeq) this.#schedule(this.#debounceMs);
		}
	}

	async #run(): Promise<void> {
		const log = this.#log;
		if (!log || this.#halted) return;
		if (!this.#reconciled) {
			if (!(await this.#reconcile(log))) return;
		}
		let batchLimit = MAX_BATCH_ENTRIES;
		while (!this.#halted && this.#ackedSeq < log.entries.length) {
			const batch = this.#nextBatch(log, batchLimit);
			const last = batch[batch.length - 1]!.seq;
			let result: AppendEntriesResult;
			try {
				result = await this.#client.appendSessionEntries(
					log.header.id,
					{ entries: batch },
					AbortSignal.timeout(this.#requestTimeoutMs),
				);
			} catch (error) {
				if (error instanceof BackendError && POISON_STATUSES.has(error.status)) {
					if (batch.length > 1) {
						// One bad entry fails the whole batch: go one by one to find it.
						batchLimit = 1;
						continue;
					}
					this.#skipped += 1;
					this.#ackedSeq = last;
					continue;
				}
				this.#fail(this.#describeFailure(error));
				return;
			}
			if (result.divergent.length > 0) {
				this.#halt(`audit divergence at seq ${Math.min(...result.divergent)}`);
				return;
			}
			this.#ackedSeq = last;
			this.#markHealthy();
		}
		this.#markHealthy();
	}

	/** Read the backend's cursor. False when the sink cannot proceed (failure or divergence). */
	async #reconcile(log: SessionLog): Promise<boolean> {
		try {
			const summary = await this.#client.getSessionSummary(log.header.id, AbortSignal.timeout(this.#requestTimeoutMs));
			if (summary.last_seq > log.entries.length) {
				this.#halt(`audit divergence: backend has seq ${summary.last_seq}, local log ends at ${log.entries.length}`);
				return false;
			}
			this.#ackedSeq = summary.last_seq;
		} catch (error) {
			if (!(error instanceof BackendError && error.status === 404)) {
				this.#fail(this.#describeFailure(error));
				return false;
			}
			this.#ackedSeq = 0;
		}
		this.#reconciled = true;
		return true;
	}

	#nextBatch(log: SessionLog, limit: number): Array<{ seq: number; entry: unknown }> {
		const batch: Array<{ seq: number; entry: unknown }> = [];
		let bytes = 0;
		for (let i = this.#ackedSeq; i < log.entries.length && batch.length < limit; i++) {
			const entry = sanitizeEntry(log.entries[i]!);
			bytes += JSON.stringify(entry).length;
			if (batch.length > 0 && bytes > MAX_BATCH_BYTES) break;
			batch.push({ seq: i + 1, entry });
		}
		return batch;
	}

	#describeFailure(error: unknown): string {
		return error instanceof BackendError ? `backend ${error.status}: ${error.detail}` : describe(error);
	}

	/** Cursor reached the end after a failure: report recovery once. */
	#markHealthy(): void {
		this.#failures = 0;
		if (this.#state === "ok" || this.#halted) return;
		if (this.#ackedSeq < (this.#log?.entries.length ?? 0)) return;
		this.#state = "ok";
		this.#lastError = undefined;
		this.#emit();
	}

	#fail(message: string): void {
		this.#failures += 1;
		this.#lastError = message;
		if (this.#state === "degraded") return;
		this.#state = "degraded";
		this.#emit();
	}

	#halt(message: string): void {
		this.#halted = true;
		this.#lastError = message;
		this.#clearTimer();
		if (this.#state !== "degraded") {
			this.#state = "degraded";
			this.#emit();
		}
	}

	#retryDelay(): number {
		const base = Math.min(this.#backoffMaxMs, this.#backoffMinMs * 2 ** Math.max(0, this.#failures - 1));
		// Full range 50-100 % of the step: spreads reconnect storms without dropping below the minimum.
		return Math.min(this.#backoffMaxMs, Math.max(this.#backoffMinMs, base * (0.5 + this.#random() * 0.5)));
	}

	#emit(): void {
		const status = this.status();
		for (const listener of this.#listeners) {
			try {
				listener(status);
			} catch {
				// a status observer must never break the sink
			}
		}
	}
}
