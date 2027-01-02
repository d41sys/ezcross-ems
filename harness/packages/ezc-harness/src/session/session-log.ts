/**
 * Append-only JSONL session log (architecture §7.4): one header line, then
 * entries linked by `parentId`.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent session/session-manager — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import { closeSync, constants, fstatSync, lstatSync, mkdirSync, openSync, readFileSync, realpathSync, writeSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import type { AgentMessage } from "@ezcross/ezc-core";

export const SESSION_LOG_VERSION = 1;
export const MAX_SESSION_FILE_BYTES = 64 * 1024 * 1024;
const CORRUPT_PREVIEW_CHARS = 120;
const MAX_CORRUPT_RECORDS = 1000;
const O_NOFOLLOW = constants.O_NOFOLLOW ?? 0;
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

export interface SessionHeader {
	type: "session";
	version: number;
	id: string;
	timestamp: string;
}

interface EntryFields {
	id: string;
	parentId: string | null;
	timestamp: string;
}

export interface SessionMessageEntry extends EntryFields {
	type: "message";
	message: AgentMessage;
}

export interface ModelChangeEntry extends EntryFields {
	type: "model_change";
	provider: string;
	modelId: string;
}

export interface CustomEntry<T = unknown> extends EntryFields {
	type: "custom";
	customType: string;
	data?: T;
}

export type SessionEntry = SessionMessageEntry | ModelChangeEntry | CustomEntry;

/** customType of the approval audit entry. */
export const APPROVAL_ENTRY = "tool_approval";
/** customType of the run outcome entry. */
export const OUTCOME_ENTRY = "session_outcome";

export class SessionLogError extends Error {}

/** Called after an entry is written; `seq` is its 1-based position in the log. */
export type EntryListener = (entry: SessionEntry, seq: number) => void;

export interface SessionLogCorruptLine {
	line: number;
	reason: string;
	preview: string;
}

export interface SessionLogCreateOptions {
	/** Optional root boundary; rejects paths that escape this directory (including via symlinks). */
	baseDir?: string;
	/** Called when an `onAppend` listener throws instead of silently swallowing the failure. */
	onListenerError?: (error: unknown, entry: SessionEntry, seq: number) => void;
}

export interface SessionLogOpenOptions extends SessionLogCreateOptions {
	/**
	 * When true, skip corrupt or truncated entry lines after a valid header instead of throwing,
	 * recording each skipped line in `log.corruptLines` and calling `onCorruptLine` if provided.
	 * Defaults to false (strict mode).
	 */
	recoverCorruptLines?: boolean;
	/** Maximum file size in bytes accepted by `open()` (default 64 MiB). */
	maxFileBytes?: number;
	/** Diagnostic callback invoked for each skipped corrupt line in recovery mode. */
	onCorruptLine?: (warning: SessionLogCorruptLine) => void;
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorCode(error: unknown): string | undefined {
	if (typeof error === "object" && error !== null && Object.hasOwn(error, "code")) {
		const code = (error as { code?: unknown }).code;
		return typeof code === "string" ? code : undefined;
	}
	return undefined;
}

function describeError(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function validateFilePath(file: string): string {
	if (typeof file !== "string" || file.trim().length === 0) {
		throw new SessionLogError("Session file path must be a non-empty string");
	}
	if (file.includes("\0")) {
		throw new SessionLogError("Session file path must not contain NUL bytes");
	}
	return file;
}

function validateSessionId(sessionId: string): string {
	if (typeof sessionId !== "string" || sessionId.trim().length === 0) {
		throw new SessionLogError("Session id must be a non-empty string");
	}
	if (/[\0\r\n]/.test(sessionId)) {
		throw new SessionLogError("Session id must not contain control characters");
	}
	return sessionId;
}

function isInsideBaseDir(baseResolved: string, targetResolved: string): boolean {
	const rel = relative(baseResolved, targetResolved);
	return rel !== "" && !rel.startsWith("..") && !rel.startsWith("/") && !rel.startsWith("\\");
}

function isSameOrInsideBaseDir(baseResolved: string, targetResolved: string): boolean {
	const rel = relative(baseResolved, targetResolved);
	return rel === "" || (!rel.startsWith("..") && !rel.startsWith("/") && !rel.startsWith("\\"));
}

function assertWithinBaseDir(file: string, baseDir: string | undefined, requireExistingParent = false): void {
	if (baseDir === undefined) return;
	if (typeof baseDir !== "string" || baseDir.trim().length === 0 || baseDir.includes("\0")) {
		throw new SessionLogError("Invalid baseDir boundary");
	}
	const resolvedBase = resolve(baseDir);
	const resolvedFile = resolve(file);
	if (!isInsideBaseDir(resolvedBase, resolvedFile)) {
		throw new SessionLogError(`Session path escapes base directory: ${file}`);
	}

	// Verify realpath containment against the nearest existing ancestor so symlinked parents
	// cannot escape baseDir even before mkdirSync creates nested directories.
	let realBase: string;
	try {
		realBase = realpathSync(resolvedBase);
	} catch (error) {
		if (requireExistingParent) {
			throw new SessionLogError(`Base directory is inaccessible: ${baseDir} (${describeError(error)})`);
		}
		return;
	}

	let cursor = dirname(resolvedFile);
	while (true) {
		try {
			const realCursor = realpathSync(cursor);
			if (!isSameOrInsideBaseDir(realBase, realCursor)) {
				throw new SessionLogError(`Session path escapes base directory via symlink: ${file}`);
			}
			break;
		} catch (error) {
			if (error instanceof SessionLogError) throw error;
			if (errorCode(error) !== "ENOENT") {
				throw new SessionLogError(`Session parent directory is inaccessible: ${cursor} (${describeError(error)})`);
			}
			if (requireExistingParent) {
				throw new SessionLogError(`Session parent directory is inaccessible: ${cursor} (${describeError(error)})`);
			}
			const next = dirname(cursor);
			if (next === cursor) break;
			cursor = next;
		}
	}
}

function safeJsonParse(line: string): unknown {
	return JSON.parse(line, (key, value: unknown) => {
		if (FORBIDDEN_KEYS.has(key)) return undefined;
		return value;
	});
}

function stripForbiddenKeys<T>(value: T): T {
	if (Array.isArray(value)) {
		for (let i = 0; i < value.length; i++) value[i] = stripForbiddenKeys(value[i]);
		return value;
	}
	if (isPlainRecord(value)) {
		const clean: Record<string, unknown> = {};
		for (const key of Object.keys(value)) {
			if (FORBIDDEN_KEYS.has(key)) continue;
			clean[key] = stripForbiddenKeys(value[key]);
		}
		return clean as T;
	}
	return value;
}

function parseHeader(raw: unknown, file: string): SessionHeader {
	if (!isPlainRecord(raw)) {
		throw new SessionLogError(`${file}: first line is not a session header`);
	}
	if (!Object.hasOwn(raw, "type") || raw.type !== "session" || !Object.hasOwn(raw, "id") || typeof raw.id !== "string") {
		throw new SessionLogError(`${file}: first line is not a session header`);
	}
	if (raw.id.length === 0) {
		throw new SessionLogError(`${file}: session header has empty id`);
	}
	if (!Object.hasOwn(raw, "version") || raw.version !== SESSION_LOG_VERSION) {
		throw new SessionLogError(`${file}: unsupported session version ${String(raw.version)}`);
	}
	const timestamp = Object.hasOwn(raw, "timestamp") && typeof raw.timestamp === "string" ? raw.timestamp : "";
	return {
		type: "session",
		version: SESSION_LOG_VERSION,
		id: raw.id,
		timestamp,
	};
}

function validateEntry(raw: unknown): { ok: true; entry: SessionEntry } | { ok: false; reason: string } {
	if (!isPlainRecord(raw)) return { ok: false, reason: "entry is not a JSON object" };
	if (!Object.hasOwn(raw, "type") || typeof raw.type !== "string") {
		return { ok: false, reason: "entry missing string type" };
	}
	if (!Object.hasOwn(raw, "id") || typeof raw.id !== "string" || raw.id.length === 0) {
		return { ok: false, reason: "entry missing string id" };
	}
	if (!Object.hasOwn(raw, "timestamp") || typeof raw.timestamp !== "string") {
		return { ok: false, reason: "entry missing string timestamp" };
	}
	const parentId = Object.hasOwn(raw, "parentId") ? raw.parentId : null;
	if (parentId !== null && typeof parentId !== "string") {
		return { ok: false, reason: "entry parentId must be string or null" };
	}

	if (raw.type === "message") {
		if (!Object.hasOwn(raw, "message") || !isPlainRecord(raw.message)) {
			return { ok: false, reason: "message entry missing message object" };
		}
		return {
			ok: true,
			entry: {
				type: "message",
				id: raw.id,
				parentId,
				timestamp: raw.timestamp,
				message: raw.message as unknown as AgentMessage,
			},
		};
	}

	if (raw.type === "model_change") {
		if (!Object.hasOwn(raw, "provider") || typeof raw.provider !== "string" || !Object.hasOwn(raw, "modelId") || typeof raw.modelId !== "string") {
			return { ok: false, reason: "model_change entry requires string provider and modelId" };
		}
		return {
			ok: true,
			entry: {
				type: "model_change",
				id: raw.id,
				parentId,
				timestamp: raw.timestamp,
				provider: raw.provider,
				modelId: raw.modelId,
			},
		};
	}

	if (raw.type === "custom") {
		if (!Object.hasOwn(raw, "customType") || typeof raw.customType !== "string") {
			return { ok: false, reason: "custom entry requires string customType" };
		}
		const entry: CustomEntry = {
			type: "custom",
			id: raw.id,
			parentId,
			timestamp: raw.timestamp,
			customType: raw.customType,
		};
		if (Object.hasOwn(raw, "data") && raw.data !== undefined) entry.data = raw.data;
		return { ok: true, entry };
	}

	return { ok: false, reason: `unsupported entry type ${raw.type}` };
}

function initialSeq(sessionId: string, entries: readonly SessionEntry[]): number {
	const prefix = `${sessionId}:`;
	let maxSeq = entries.length;
	for (const entry of entries) {
		if (!entry.id.startsWith(prefix)) continue;
		const suffix = entry.id.slice(prefix.length);
		if (/^\d+$/.test(suffix)) {
			const parsed = Number.parseInt(suffix, 10);
			if (Number.isSafeInteger(parsed) && parsed > maxSeq) maxSeq = parsed;
		}
	}
	return maxSeq;
}

function linePreview(line: string): string {
	return line.length <= CORRUPT_PREVIEW_CHARS ? line : `${line.slice(0, CORRUPT_PREVIEW_CHARS)}…`;
}

export class SessionLog {
	readonly file: string;
	readonly header: SessionHeader;
	readonly #entries: SessionEntry[];
	readonly #corruptLines: SessionLogCorruptLine[];
	readonly #appendListeners = new Set<EntryListener>();
	readonly #onListenerError: ((error: unknown, entry: SessionEntry, seq: number) => void) | undefined;
	readonly #baseDir: string | undefined;
	#seq: number;
	/** The file ends in the middle of a line: the process died, or the disk was full, while it was written. */
	#torn = false;
	#listenerErrorCount = 0;

	private constructor(
		file: string,
		header: SessionHeader,
		entries: SessionEntry[],
		corruptLines: SessionLogCorruptLine[],
		options: SessionLogCreateOptions = {},
	) {
		this.file = file;
		this.header = header;
		this.#entries = entries;
		this.#corruptLines = corruptLines;
		this.#onListenerError = options.onListenerError;
		this.#baseDir = options.baseDir;
		this.#seq = initialSeq(header.id, entries);
	}

	/** Start a new log; refuses to overwrite an existing file or follow a symlink. */
	static create(file: string, sessionId: string, options: SessionLogCreateOptions = {}): SessionLog {
		validateFilePath(file);
		validateSessionId(sessionId);
		assertWithinBaseDir(file, options.baseDir);

		try {
			const existing = lstatSync(file);
			if (existing.isSymbolicLink()) {
				throw new SessionLogError(`Refusing to create session log over symlink: ${file}`);
			}
			throw new SessionLogError(`Session file already exists: ${file}`);
		} catch (error) {
			if (error instanceof SessionLogError) throw error;
			if (errorCode(error) !== "ENOENT") {
				throw new SessionLogError(`Cannot inspect session file ${file}: ${describeError(error)}`);
			}
		}

		mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
		assertWithinBaseDir(file, options.baseDir, true);

		const header: SessionHeader = { type: "session", version: SESSION_LOG_VERSION, id: sessionId, timestamp: new Date().toISOString() };
		const payload = `${JSON.stringify(header)}\n`;
		let fd: number;
		try {
			fd = openSync(file, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | O_NOFOLLOW, 0o600);
		} catch (error) {
			const code = errorCode(error);
			if (code === "EEXIST") throw new SessionLogError(`Session file already exists: ${file}`);
			if (code === "ELOOP") throw new SessionLogError(`Refusing to create session log over symlink: ${file}`);
			throw new SessionLogError(`Cannot create session file ${file}: ${describeError(error)}`);
		}
		try {
			writeSync(fd, payload, null, "utf8");
		} finally {
			closeSync(fd);
		}
		return new SessionLog(file, header, [], [], options);
	}

	/** Load an existing log; further appends go to the same file. Refuses symlinks and oversized files. */
	static open(file: string, options: SessionLogOpenOptions = {}): SessionLog {
		validateFilePath(file);
		assertWithinBaseDir(file, options.baseDir, true);

		const maxFileBytes =
			typeof options.maxFileBytes === "number" && Number.isFinite(options.maxFileBytes) && options.maxFileBytes > 0
				? options.maxFileBytes
				: MAX_SESSION_FILE_BYTES;

		let preStat: ReturnType<typeof lstatSync>;
		try {
			preStat = lstatSync(file);
		} catch (error) {
			throw new SessionLogError(`Cannot open session file ${file}: ${describeError(error)}`);
		}
		if (preStat.isSymbolicLink()) {
			throw new SessionLogError(`Refusing to open symlink session file: ${file}`);
		}
		if (!preStat.isFile()) {
			throw new SessionLogError(`Session path is not a regular file: ${file}`);
		}
		if (preStat.size > maxFileBytes) {
			throw new SessionLogError(`Session file exceeds maximum size (${preStat.size} > ${maxFileBytes} bytes): ${file}`);
		}

		let fd: number;
		try {
			fd = openSync(file, constants.O_RDONLY | O_NOFOLLOW);
		} catch (error) {
			if (errorCode(error) === "ELOOP") {
				throw new SessionLogError(`Refusing to open symlink session file: ${file}`);
			}
			throw new SessionLogError(`Cannot open session file ${file}: ${describeError(error)}`);
		}

		let rawContent: string;
		try {
			const fdStat = fstatSync(fd);
			if (!fdStat.isFile()) {
				throw new SessionLogError(`Session path is not a regular file: ${file}`);
			}
			if (fdStat.size > maxFileBytes) {
				throw new SessionLogError(`Session file exceeds maximum size (${fdStat.size} > ${maxFileBytes} bytes): ${file}`);
			}
			rawContent = readFileSync(fd, "utf8");
		} finally {
			closeSync(fd);
		}

		const rawLines = rawContent.split("\n");
		const nonEmpty: Array<{ lineNumber: number; text: string }> = [];
		for (let i = 0; i < rawLines.length; i++) {
			const text = rawLines[i]!.replace(/\r$/, "");
			if (text.trim().length > 0) nonEmpty.push({ lineNumber: i + 1, text });
		}
		if (nonEmpty.length === 0) throw new SessionLogError(`Empty session file: ${file}`);

		const first = nonEmpty[0]!;
		let headerRaw: unknown;
		try {
			headerRaw = stripForbiddenKeys(safeJsonParse(first.text));
		} catch {
			throw new SessionLogError(`${file}:${first.lineNumber}: not valid JSON`);
		}
		const header = parseHeader(headerRaw, file);

		const recover = options.recoverCorruptLines === true;
		const entries: SessionEntry[] = [];
		const corruptLines: SessionLogCorruptLine[] = [];

		for (let i = 1; i < nonEmpty.length; i++) {
			const item = nonEmpty[i]!;
			let parsed: unknown;
			try {
				parsed = stripForbiddenKeys(safeJsonParse(item.text));
			} catch (error) {
				if (!recover) {
					throw new SessionLogError(`${file}:${item.lineNumber}: not valid JSON`);
				}
				const warning: SessionLogCorruptLine = {
					line: item.lineNumber,
					reason: `not valid JSON: ${describeError(error)}`,
					preview: linePreview(item.text),
				};
				if (corruptLines.length < MAX_CORRUPT_RECORDS) corruptLines.push(warning);
				SessionLog.#notifyCorruptLine(options.onCorruptLine, warning);
				continue;
			}

			const validated = validateEntry(parsed);
			if (!validated.ok) {
				if (!recover) {
					throw new SessionLogError(`${file}:${item.lineNumber}: ${validated.reason}`);
				}
				const warning: SessionLogCorruptLine = {
					line: item.lineNumber,
					reason: validated.reason,
					preview: linePreview(item.text),
				};
				if (corruptLines.length < MAX_CORRUPT_RECORDS) corruptLines.push(warning);
				SessionLog.#notifyCorruptLine(options.onCorruptLine, warning);
				continue;
			}
			entries.push(validated.entry);
		}

		const log = new SessionLog(file, header, entries, corruptLines, options);
		log.#torn = !rawContent.endsWith("\n");
		return log;
	}

	static #notifyCorruptLine(callback: ((warning: SessionLogCorruptLine) => void) | undefined, warning: SessionLogCorruptLine): void {
		if (!callback) return;
		try {
			callback(warning);
		} catch (error) {
			process.stderr.write(`[session-log] onCorruptLine callback threw at line ${warning.line}: ${describeError(error)}\n`);
		}
	}

	get entries(): readonly SessionEntry[] {
		return this.#entries;
	}

	/** Corrupt or malformed lines skipped during `open(..., { recoverCorruptLines: true })`. */
	get corruptLines(): readonly SessionLogCorruptLine[] {
		return this.#corruptLines;
	}

	get corruptLineCount(): number {
		return this.#corruptLines.length;
	}

	/** Number of append listener invocations that threw an error. */
	get listenerErrorCount(): number {
		return this.#listenerErrorCount;
	}

	/**
	 * Observe every entry as it is appended, whichever `append*` wrote it. A throwing listener
	 * never fails the append; failures are counted and forwarded to `onListenerError`.
	 * Returns the unsubscribe function.
	 */
	onAppend(listener: EntryListener): () => void {
		this.#appendListeners.add(listener);
		return () => this.#appendListeners.delete(listener);
	}

	appendMessage(message: AgentMessage): SessionMessageEntry {
		return this.#write(fields => ({ type: "message", ...fields, message }));
	}

	appendModelChange(provider: string, modelId: string): ModelChangeEntry {
		return this.#write(fields => ({ type: "model_change", ...fields, provider, modelId }));
	}

	appendCustom<T>(customType: string, data?: T): CustomEntry<T> {
		return this.#write(fields => ({ type: "custom", ...fields, customType, data }));
	}

	#nextFields(): { seq: number; fields: EntryFields } {
		const seq = this.#seq + 1;
		const last = this.#entries[this.#entries.length - 1];
		return {
			seq,
			fields: { id: `${this.header.id}:${seq}`, parentId: last?.id ?? null, timestamp: new Date().toISOString() },
		};
	}

	#write<E extends SessionEntry>(build: (fields: EntryFields) => E): E {
		assertWithinBaseDir(this.file, this.#baseDir, true);
		const { seq, fields } = this.#nextFields();
		const entry = build(fields);
		let payload: string;
		try {
			payload = `${JSON.stringify(entry)}\n`;
		} catch (error) {
			throw new SessionLogError(`Failed to serialize session entry ${entry.id}: ${describeError(error)}`);
		}

		let fd: number;
		try {
			fd = openSync(this.file, constants.O_WRONLY | constants.O_APPEND | O_NOFOLLOW);
		} catch (error) {
			if (errorCode(error) === "ELOOP") {
				throw new SessionLogError(`Refusing to append to symlink session file: ${this.file}`);
			}
			throw new SessionLogError(`Cannot append to session file ${this.file}: ${describeError(error)}`);
		}
		try {
			if (!fstatSync(fd).isFile()) {
				throw new SessionLogError(`Session path is not a regular file: ${this.file}`);
			}
			const bytes = Buffer.from(this.#torn ? `\n${payload}` : payload, "utf8");
			this.#torn = true;
			for (let at = 0; at < bytes.length; ) at += writeSync(fd, bytes, at);
			this.#torn = false;
		} finally {
			closeSync(fd);
		}

		this.#seq = seq;
		this.#entries.push(entry);
		const entrySeq = this.#entries.length;
		for (const listener of [...this.#appendListeners]) {
			try {
				listener(entry, entrySeq);
			} catch (error) {
				// Observers (audit copy) must never break the log, but errors are tracked and reported.
				this.#listenerErrorCount += 1;
				if (this.#onListenerError) {
					try {
						this.#onListenerError(error, entry, entrySeq);
					} catch (callbackError) {
						process.stderr.write(`[session-log] onListenerError callback threw: ${describeError(callbackError)}\n`);
					}
				}
			}
		}
		return entry;
	}
}

export interface RestoredSession {
	sessionId: string;
	messages: AgentMessage[];
	modelId: string | undefined;
	provider: string | undefined;
}

/**
 * Gives every tool call a result, and leaves out a result without its call: a model refuses a
 * transcript where one is missing. That happens when the process dies while a tool runs.
 */
function withAllResults(messages: AgentMessage[]): AgentMessage[] {
	const whole: AgentMessage[] = [];
	const open = new Map<string, string>();
	const closeOpen = (timestamp: number) => {
		for (const [toolCallId, toolName] of open) {
			whole.push({
				role: "toolResult",
				toolCallId,
				toolName,
				content: [{ type: "text", text: "Interrupted: the server stopped before this tool gave a result. It may have run." }],
				isError: true,
				timestamp,
			});
		}
		open.clear();
	};
	for (const message of messages) {
		if (message.role === "toolResult") {
			if (open.delete(message.toolCallId)) whole.push(message);
			continue;
		}
		closeOpen(message.timestamp);
		whole.push(message);
		// The calls of a reply that failed are not sent to the model again.
		if (message.role !== "assistant" || message.stopReason === "error" || message.stopReason === "aborted") continue;
		for (const part of message.content) if (part.type === "toolCall") open.set(part.id, part.name);
	}
	closeOpen(Date.now());
	return whole;
}

/** Rebuild the transcript and the last model selection from a log. */
export function restoreSession(log: SessionLog): RestoredSession {
	const messages: AgentMessage[] = [];
	let modelId: string | undefined;
	let provider: string | undefined;
	for (const entry of log.entries) {
		if (!isPlainRecord(entry)) continue;
		if (entry.type === "message" && Object.hasOwn(entry, "message") && isPlainRecord(entry.message)) {
			messages.push(entry.message as unknown as AgentMessage);
		} else if (
			entry.type === "model_change" &&
			Object.hasOwn(entry, "modelId") &&
			typeof entry.modelId === "string" &&
			Object.hasOwn(entry, "provider") &&
			typeof entry.provider === "string"
		) {
			modelId = entry.modelId;
			provider = entry.provider;
		}
	}
	return { sessionId: log.header.id, messages: withAllResults(messages), modelId, provider };
}
