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

import { lstatSync } from "node:fs";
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

export interface AuditSinkErrorEvent {
	source: "attach" | "flush" | "listener" | "sanitize" | "drain" | "reconcile" | "append";
	message: string;
	error?: unknown;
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
	/** Structured diagnostic callback invoked for sink, listener, path, and sanitization errors. */
	onError?: (event: AuditSinkErrorEvent) => void;
}

export const MAX_BATCH_ENTRIES = 100;
/** Soft cap on one batch's serialized size; a single larger entry still goes alone. */
const MAX_BATCH_BYTES = 2 * 1024 * 1024;
export const MAX_STRING_CHARS = 100_000;
export const FLUSH_TIMEOUT_MS = 3000;
const MAX_SANITIZE_DEPTH = 64;
/** The backend rejected the entry itself; retrying cannot help, so the sink moves past it. */
const POISON_STATUSES = new Set([400, 413, 422]);
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

const SECRET_PATTERNS: ReadonlyArray<{ pattern: RegExp; replacement: string }> = [
	{ pattern: /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g, replacement: "[redacted]" },
	{ pattern: /sk-ant-[\w-]+/g, replacement: "[redacted]" },
	{ pattern: /sk-[\w-]{20,}/g, replacement: "[redacted]" },
	{ pattern: /\bgh[pousr]_[A-Za-z0-9_]{20,}\b/g, replacement: "[redacted]" },
	{ pattern: /\bgithub_pat_[A-Za-z0-9_]{20,}\b/g, replacement: "[redacted]" },
	{ pattern: /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g, replacement: "[redacted]" },
	{ pattern: /Bearer\s+\S+/gi, replacement: "[redacted]" },
	{ pattern: /Basic\s+[A-Za-z0-9+/=]{8,}/gi, replacement: "[redacted]" },
	{ pattern: /eyJ[\w-]+\.[\w-]+\.[\w-]+/g, replacement: "[redacted]" },
	{ pattern: /(https?:\/\/)([^:@\s/]+):([^@\s/]+)@/gi, replacement: "$1[redacted]@" },
];

/**
 * Copy of `entry` that is safe to leave the machine: secrets redacted, image data dropped,
 * oversized strings cut, non-finite numbers normalized, cycles and BigInts rendered safely.
 * The local log is never touched.
 */
export function sanitizeEntry(entry: SessionEntry): unknown {
	const seen = new WeakSet<object>();
	return sanitizeValue(entry, seen, 0);
}

function sanitizeValue(value: unknown, seen: WeakSet<object>, depth: number): unknown {
	if (value === null || value === undefined) return value;
	switch (typeof value) {
		case "string":
			return sanitizeString(value);
		case "number":
			return Number.isFinite(value) ? value : null;
		case "boolean":
			return value;
		case "bigint":
			return value.toString();
		case "symbol":
		case "function":
			return undefined;
		default:
			break;
	}

	if (typeof value !== "object") return undefined;
	if (depth >= MAX_SANITIZE_DEPTH) return "[max-depth]";
	if (seen.has(value)) return "[circular]";

	// Respect custom toJSON (e.g. Date) while isolating any throwing implementation.
	const maybeToJson = safeGetProperty(value, "toJSON");
	if (maybeToJson.ok && typeof maybeToJson.value === "function") {
		try {
			const serialized = (maybeToJson.value as () => unknown).call(value);
			if (serialized !== value) {
				seen.add(value);
				try {
					return sanitizeValue(serialized, seen, depth + 1);
				} finally {
					seen.delete(value);
				}
			}
		} catch {
			return "[unreadable]";
		}
	}

	if (isImageBlock(value)) {
		const mimeType = typeof value.mimeType === "string" ? sanitizeString(value.mimeType) : value.mimeType;
		return mimeType === undefined ? { type: "image", omitted: true } : { type: "image", omitted: true, mimeType };
	}

	seen.add(value);
	try {
		if (Array.isArray(value)) {
			const out: unknown[] = [];
			for (let i = 0; i < value.length; i++) {
				const prop = safeGetProperty(value, i);
				if (!prop.ok) {
					out.push("[unreadable]");
					continue;
				}
				const sanitized = sanitizeValue(prop.value, seen, depth + 1);
				out.push(sanitized === undefined ? null : sanitized);
			}
			return out;
		}

		const out: Record<string, unknown> = {};
		let keys: string[];
		try {
			keys = Object.keys(value);
		} catch {
			return "[unreadable]";
		}
		for (const key of keys) {
			if (FORBIDDEN_KEYS.has(key)) continue;
			const prop = safeGetProperty(value, key);
			if (!prop.ok) {
				out[key] = "[unreadable]";
				continue;
			}
			const sanitized = sanitizeValue(prop.value, seen, depth + 1);
			if (sanitized !== undefined) out[key] = sanitized;
		}
		return out;
	} finally {
		seen.delete(value);
	}
}

function safeGetProperty(target: object, key: PropertyKey): { ok: true; value: unknown } | { ok: false } {
	try {
		return { ok: true, value: Reflect.get(target, key) };
	} catch {
		return { ok: false };
	}
}

function isImageBlock(value: unknown): value is { type: "image"; data: string; mimeType?: string } {
	if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
	const typeProp = safeGetProperty(value, "type");
	const dataProp = safeGetProperty(value, "data");
	return typeProp.ok && dataProp.ok && typeProp.value === "image" && typeof dataProp.value === "string";
}

function sanitizeString(text: string): string {
	let out = text;
	for (const { pattern, replacement } of SECRET_PATTERNS) {
		pattern.lastIndex = 0;
		out = out.replace(pattern, replacement);
	}
	if (out.length > MAX_STRING_CHARS) {
		out = `${out.slice(0, MAX_STRING_CHARS)}…[truncated ${out.length - MAX_STRING_CHARS} chars]`;
	}
	return out;
}

function describe(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function clampDurationMs(value: number | undefined, fallback: number, min = 0): number {
	if (typeof value !== "number" || !Number.isFinite(value)) return fallback;
	return Math.max(min, value);
}

function isEnoent(error: unknown): boolean {
	return typeof error === "object" && error !== null && "code" in error && (error as { code?: unknown }).code === "ENOENT";
}

function minFiniteNumber(values: readonly unknown[]): number | undefined {
	let min: number | undefined;
	for (const value of values) {
		if (typeof value === "number" && Number.isFinite(value)) {
			min = min === undefined ? value : Math.min(min, value);
		}
	}
	return min;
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
	readonly #onError: ((event: AuditSinkErrorEvent) => void) | undefined;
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
	#closing: Promise<void> | undefined;
	#timer: ReturnType<typeof setTimeout> | undefined;
	#inflight: Promise<void> | undefined;

	constructor(options: AuditSinkOptions) {
		this.#client = options.client;
		this.#debounceMs = clampDurationMs(options.debounceMs, 300, 0);
		this.#backoffMinMs = clampDurationMs(options.backoffMinMs, 1000, 1);
		this.#backoffMaxMs = Math.max(this.#backoffMinMs, clampDurationMs(options.backoffMaxMs, 60_000, 1));
		this.#requestTimeoutMs = clampDurationMs(options.requestTimeoutMs, 15_000, 1);
		this.#random = options.random ?? Math.random;
		this.#onError = options.onError;
	}

	attach(log: SessionLog): void {
		if (this.#log || this.#closed) return;
		this.#log = log;
		const pathProblem = this.#validateLogPath(log.file);
		if (pathProblem) {
			this.#reportError("attach", pathProblem);
			this.#halt(pathProblem);
			return;
		}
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
		if (!this.#log || this.#halted || this.#closed) return;
		this.#clearTimer();
		const timeoutMs = clampDurationMs(options.timeoutMs, FLUSH_TIMEOUT_MS, 0);
		const { promise: expired, resolve } = Promise.withResolvers<void>();
		const timeout = setTimeout(resolve, timeoutMs);
		try {
			await Promise.race([this.#ensureDrain(), expired]);
		} catch (error) {
			// #drain never rejects; report any unexpected failure rather than swallowing silently.
			this.#reportError("flush", `unexpected flush error: ${describe(error)}`, error);
		} finally {
			clearTimeout(timeout);
		}
	}

	async close(options: { timeoutMs?: number } = {}): Promise<void> {
		if (this.#closed) return;
		if (this.#closing) return this.#closing;
		this.#closing = (async () => {
			try {
				await this.flush(options);
			} finally {
				this.#closed = true;
				this.#clearTimer();
				this.#unsubscribeLog?.();
				this.#unsubscribeLog = undefined;
				this.#closing = undefined;
			}
		})();
		return this.#closing;
	}

	#validateLogPath(file: string): string | undefined {
		if (typeof file !== "string" || file.trim().length === 0) {
			return "audit refused: session log path is empty";
		}
		if (file.includes("\0")) {
			return "audit refused: session log path contains NUL byte";
		}
		try {
			const stat = lstatSync(file);
			if (stat.isSymbolicLink()) {
				return `audit refused: session log path is a symlink: ${file}`;
			}
			if (!stat.isFile()) {
				return `audit refused: session log path is not a regular file: ${file}`;
			}
		} catch (error) {
			if (!isEnoent(error)) {
				return `audit refused: cannot inspect session log path ${file}: ${describe(error)}`;
			}
		}
		return undefined;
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
			const message = describe(error);
			this.#reportError("drain", message, error);
			this.#fail(message);
		} finally {
			this.#inflight = undefined;
			if (!this.#closed && !this.#halted) {
				if (this.#state === "degraded") this.#schedule(this.#retryDelay());
				// An append may land between #run's last length check and here (microtask gap).
				else if ((this.#log?.entries.length ?? 0) > this.#ackedSeq) this.#schedule(this.#debounceMs);
			}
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
			if (batch.length === 0) break;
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
					this.#reportError("append", `skipped poison entry at seq ${last}: ${this.#describeFailure(error)}`, error);
					this.#skipped += 1;
					this.#ackedSeq = last;
					continue;
				}
				const message = this.#describeFailure(error);
				this.#reportError("append", message, error);
				this.#fail(message);
				return;
			}
			const divergent = Array.isArray(result?.divergent) ? result.divergent : [];
			if (divergent.length > 0) {
				const firstDivergent = minFiniteNumber(divergent);
				const message =
					firstDivergent !== undefined ? `audit divergence at seq ${firstDivergent}` : "audit divergence detected";
				this.#reportError("append", message);
				this.#halt(message);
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
			if (!Number.isInteger(summary.last_seq) || summary.last_seq < 0) {
				const message = `invalid backend summary last_seq: ${String(summary.last_seq)}`;
				this.#reportError("reconcile", message);
				this.#fail(message);
				return false;
			}
			if (summary.last_seq > log.entries.length) {
				const message = `audit divergence: backend has seq ${summary.last_seq}, local log ends at ${log.entries.length}`;
				this.#reportError("reconcile", message);
				this.#halt(message);
				return false;
			}
			this.#ackedSeq = summary.last_seq;
		} catch (error) {
			if (!(error instanceof BackendError && error.status === 404)) {
				const message = this.#describeFailure(error);
				this.#reportError("reconcile", message, error);
				this.#fail(message);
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
			const rawEntry = log.entries[i];
			if (!rawEntry) continue;
			const entry = sanitizeEntry(rawEntry);
			const serialized = JSON.stringify(entry) ?? "null";
			bytes += Buffer.byteLength(serialized, "utf8");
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
		let sample: number;
		try {
			sample = this.#random();
		} catch (error) {
			this.#reportError("drain", `random source threw: ${describe(error)}`, error);
			sample = 0.5;
		}
		const jitter = typeof sample === "number" && Number.isFinite(sample) ? Math.min(1, Math.max(0, sample)) : 0.5;
		const exponent = Math.min(30, Math.max(0, this.#failures - 1));
		const base = Math.min(this.#backoffMaxMs, this.#backoffMinMs * 2 ** exponent);
		// Full range 50-100 % of the step: spreads reconnect storms without dropping below the minimum.
		return Math.min(this.#backoffMaxMs, Math.max(this.#backoffMinMs, base * (0.5 + jitter * 0.5)));
	}

	#emit(): void {
		const status = this.status();
		for (const listener of [...this.#listeners]) {
			try {
				listener(status);
			} catch (error) {
				// A status observer must never break the sink, but report its failure explicitly.
				this.#reportError("listener", `status listener threw: ${describe(error)}`, error);
			}
		}
	}

	#reportError(source: AuditSinkErrorEvent["source"], message: string, error?: unknown): void {
		if (!this.#onError) return;
		try {
			this.#onError(error === undefined ? { source, message } : { source, message, error });
		} catch (callbackError) {
			process.stderr.write(`[audit-sink] onError callback threw (${source}): ${describe(callbackError)}\n`);
		}
	}
}
