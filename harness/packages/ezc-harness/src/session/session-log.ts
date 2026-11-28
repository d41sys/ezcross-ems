/**
 * Append-only JSONL session log (architecture §7.4): one header line, then
 * entries linked by `parentId`.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent session/session-manager — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { dirname } from "node:path";
import type { AgentMessage } from "@ezcross/ezc-core";

export const SESSION_LOG_VERSION = 1;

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

export class SessionLog {
	readonly file: string;
	readonly header: SessionHeader;
	readonly #entries: SessionEntry[];
	readonly #appendListeners = new Set<EntryListener>();
	#seq: number;

	private constructor(file: string, header: SessionHeader, entries: SessionEntry[]) {
		this.file = file;
		this.header = header;
		this.#entries = entries;
		this.#seq = entries.length;
	}

	/** Start a new log; refuses to overwrite an existing file. */
	static create(file: string, sessionId: string): SessionLog {
		if (existsSync(file)) throw new SessionLogError(`Session file already exists: ${file}`);
		mkdirSync(dirname(file), { recursive: true });
		const header: SessionHeader = { type: "session", version: SESSION_LOG_VERSION, id: sessionId, timestamp: new Date().toISOString() };
		appendFileSync(file, `${JSON.stringify(header)}\n`);
		return new SessionLog(file, header, []);
	}

	/** Load an existing log; further appends go to the same file. */
	static open(file: string): SessionLog {
		const lines = readFileSync(file, "utf8").split("\n").filter(line => line.trim().length > 0);
		if (lines.length === 0) throw new SessionLogError(`Empty session file: ${file}`);
		const parsed = lines.map((line, n) => {
			try {
				return JSON.parse(line) as SessionHeader | SessionEntry;
			} catch {
				throw new SessionLogError(`${file}:${n + 1}: not valid JSON`);
			}
		});
		const header = parsed[0] as SessionHeader;
		if (header.type !== "session" || typeof header.id !== "string") {
			throw new SessionLogError(`${file}: first line is not a session header`);
		}
		if (header.version !== SESSION_LOG_VERSION) {
			throw new SessionLogError(`${file}: unsupported session version ${header.version}`);
		}
		return new SessionLog(file, header, parsed.slice(1) as SessionEntry[]);
	}

	get entries(): readonly SessionEntry[] {
		return this.#entries;
	}

	/**
	 * Observe every entry as it is appended, whichever `append*` wrote it. A throwing listener
	 * never fails the append. Returns the unsubscribe function.
	 */
	onAppend(listener: EntryListener): () => void {
		this.#appendListeners.add(listener);
		return () => this.#appendListeners.delete(listener);
	}

	appendMessage(message: AgentMessage): SessionMessageEntry {
		return this.#write({ type: "message", ...this.#fields(), message });
	}

	appendModelChange(provider: string, modelId: string): ModelChangeEntry {
		return this.#write({ type: "model_change", ...this.#fields(), provider, modelId });
	}

	appendCustom<T>(customType: string, data?: T): CustomEntry<T> {
		return this.#write({ type: "custom", ...this.#fields(), customType, data });
	}

	#fields(): EntryFields {
		this.#seq += 1;
		const last = this.#entries[this.#entries.length - 1];
		return { id: `${this.header.id}:${this.#seq}`, parentId: last?.id ?? null, timestamp: new Date().toISOString() };
	}

	#write<E extends SessionEntry>(entry: E): E {
		appendFileSync(this.file, `${JSON.stringify(entry)}\n`);
		this.#entries.push(entry);
		for (const listener of this.#appendListeners) {
			try {
				listener(entry, this.#entries.length);
			} catch {
				// observers (audit copy) must never break the log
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

/** Rebuild the transcript and the last model selection from a log. */
export function restoreSession(log: SessionLog): RestoredSession {
	const messages: AgentMessage[] = [];
	let modelId: string | undefined;
	let provider: string | undefined;
	for (const entry of log.entries) {
		if (entry.type === "message") messages.push(entry.message);
		else if (entry.type === "model_change") {
			modelId = entry.modelId;
			provider = entry.provider;
		}
	}
	return { sessionId: log.header.id, messages, modelId, provider };
}
