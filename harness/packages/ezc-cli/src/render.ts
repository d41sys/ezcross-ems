/**
 * Compact terminal rendering of AgentSession events.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/print-mode event
 * shaping — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

import { appendFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import type { AgentMessage } from "@ezcross/ezc-core";
import type { AgentSessionEvent } from "@ezcross/ezc-harness";
import type { WriteFn } from "./io.ts";

const MAX_SERIALIZE_DEPTH = 64;
const MAX_PENDING_ESC = 4096;

// Matches OSC, DCS/SOS/PM/APC, CSI, 2-char ESC, and 8-bit C1 CSI/OSC escape sequences.
const ANSI_ESCAPE_RE =
	/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)|\x1b[PX^_][\s\S]*?(?:\x1b\\|$)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|\x9b[0-?]*[ -/]*[@-~]|\x9d[^\x07\x9c]*(?:\x07|\x9c)/g;
const MULTILINE_CONTROL_RE = /[\x00-\x08\x0b-\x1f\x7f-\x9f]/g;
const INLINE_CONTROL_RE = /[\x00-\x1f\x7f-\x9f]/g;
// Trailing incomplete escape sequence or lone CR at the end of a streaming chunk.
const TRAILING_PARTIAL_ESC_RE =
	/(?:\x1b(?:\][^\x07\x1b]*|\[[0-?]*[ -/]*|[PX^_](?:[^\x1b]|\x1b(?!\\))*)?|\x9b[0-?]*[ -/]*|\x9d[^\x07\x9c]*|\r)$/;

function isHighSurrogate(code: number): boolean {
	return code >= 0xd800 && code <= 0xdbff;
}

/** Truncate `text` to at most `maxLen` UTF-16 code units without splitting surrogate pairs. */
export function truncateSafe(text: string, maxLen: number): string {
	if (maxLen <= 0) return "";
	if (text.length <= maxLen) return text;
	if (maxLen <= 3) {
		let end = maxLen;
		if (end > 0 && isHighSurrogate(text.charCodeAt(end - 1))) end -= 1;
		return text.slice(0, end);
	}
	let end = maxLen - 3;
	if (end > 0 && isHighSurrogate(text.charCodeAt(end - 1))) end -= 1;
	return `${text.slice(0, end)}...`;
}

/** Strip ANSI/OSC/CSI/DCS sequences and dangerous control chars while keeping `\n` and `\t`. */
export function sanitizeTerminalText(text: string): string {
	return text
		.replace(/\r\n/g, "\n")
		.replace(ANSI_ESCAPE_RE, "")
		.replace(MULTILINE_CONTROL_RE, "");
}

/** Strip ANSI/OSC/CSI/DCS sequences and collapse newlines/tabs into single spaces for one-line output. */
export function sanitizeInlineText(text: string): string {
	return text
		.replace(ANSI_ESCAPE_RE, "")
		.replace(/[\r\n\t]+/g, " ")
		.replace(INLINE_CONTROL_RE, "");
}

function normalizeForJson(value: unknown, ancestors: Set<object>, depth: number): unknown {
	if (value === null || typeof value === "boolean" || typeof value === "string") return value;
	if (typeof value === "number") return Number.isFinite(value) ? value : null;
	if (typeof value === "bigint") return value.toString();
	if (typeof value === "undefined" || typeof value === "function" || typeof value === "symbol") return undefined;
	if (typeof value !== "object") return String(value);

	if (depth >= MAX_SERIALIZE_DEPTH) return "[MaxDepth]";
	if (ancestors.has(value)) return "[Circular]";

	ancestors.add(value);
	try {
		const maybeToJson = (value as { toJSON?: unknown }).toJSON;
		if (typeof maybeToJson === "function") {
			let converted: unknown;
			try {
				converted = maybeToJson.call(value);
			} catch {
				return "[Unserializable]";
			}
			if (converted !== value) {
				return normalizeForJson(converted, ancestors, depth + 1);
			}
		}

		if (Array.isArray(value)) {
			const out: unknown[] = new Array(value.length);
			for (let i = 0; i < value.length; i++) {
				try {
					const item = normalizeForJson(value[i], ancestors, depth + 1);
					out[i] = item === undefined ? null : item;
				} catch {
					out[i] = "[Unserializable]";
				}
			}
			return out;
		}

		const out: Record<string, unknown> = Object.create(null) as Record<string, unknown>;
		let keys: string[];
		try {
			keys = Object.keys(value);
		} catch {
			return "[Unserializable]";
		}
		for (const key of keys) {
			let prop: unknown;
			try {
				prop = (value as Record<string, unknown>)[key];
			} catch {
				out[key] = "[Unserializable]";
				continue;
			}
			const normalized = normalizeForJson(prop, ancestors, depth + 1);
			if (normalized !== undefined) out[key] = normalized;
		}
		return out;
	} finally {
		ancestors.delete(value);
	}
}

/** Cycle-safe, BigInt-safe, getter-safe JSON serialization that never throws. */
export function safeJsonStringify(value: unknown): string {
	try {
		const normalized = normalizeForJson(value, new Set<object>(), 0);
		const text = JSON.stringify(normalized);
		return text === undefined ? "null" : text;
	} catch {
		return '"[Unserializable]"';
	}
}

export function compactArgs(args: unknown): string {
	if (args === undefined) return "undefined";
	const text = safeJsonStringify(args);
	return truncateSafe(sanitizeInlineText(text), 120);
}

function assistantText(message: AgentMessage): string {
	if (!message || message.role !== "assistant" || !Array.isArray(message.content)) return "";
	const parts: string[] = [];
	for (const block of message.content) {
		if (block && block.type === "text" && typeof block.text === "string") {
			parts.push(block.text);
		}
	}
	return parts.join("");
}

export interface RenderOptions {
	stdout: WriteFn;
	/** Where audit-copy status lines go (default: stdout). */
	stderr?: WriteFn;
	/** When true, emit every event as one JSON line (print `--json`). */
	json?: boolean;
	/** Append raw events as JSONL. */
	traceFile?: string;
}

export interface SessionRenderer {
	handle(event: AgentSessionEvent): void;
	/** Final assistant text collected during the last prompt. */
	lastAssistantText(): string;
	/** All agent messages seen via message_end (for `--json` transcript). */
	transcript(): AgentMessage[];
}

/** Attach a streaming-friendly renderer; returns a disposable handle. */
export function createSessionRenderer(options: RenderOptions): SessionRenderer {
	let sawTextDelta = false;
	let lastText = "";
	let pendingEsc = "";
	const messages: AgentMessage[] = [];

	if (options.traceFile) {
		mkdirSync(dirname(options.traceFile), { recursive: true });
	}

	function trace(event: AgentSessionEvent): void {
		if (!options.traceFile) return;
		appendFileSync(options.traceFile, `${safeJsonStringify(event)}\n`, { encoding: "utf8", mode: 0o600 });
	}

	function emitSanitizedDelta(delta: string): void {
		const combined = pendingEsc + delta;
		pendingEsc = "";
		if (!combined) return;

		// Only scan for trailing incomplete escape sequences when ESC, C1, or CR is present.
		const match = /[\x1b\x9b\x9d\r]/.test(combined) ? TRAILING_PARTIAL_ESC_RE.exec(combined) : null;
		let ready = combined;
		if (match) {
			const tail = match[0];
			// Complete 2-char ESC or complete CSI/OSC/DCS sequences are NOT partial; only hold incomplete ones.
			const isComplete =
				/^(?:\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[PX^_][\s\S]*?\x1b\\|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|\x9b[0-?]*[ -/]*[@-~]|\x9d[^\x07\x9c]*(?:\x07|\x9c))$/.test(
					tail,
				);
			if (!isComplete && tail.length <= MAX_PENDING_ESC) {
				pendingEsc = tail;
				ready = combined.slice(0, match.index);
			}
		}

		const safe = sanitizeTerminalText(ready);
		if (safe) {
			options.stdout(safe);
			sawTextDelta = true;
		}
	}

	function handle(event: AgentSessionEvent): void {
		trace(event);
		if (options.json) {
			options.stdout(`${safeJsonStringify(event)}\n`);
			if (event.type === "message_end") messages.push(event.message);
			return;
		}

		switch (event.type) {
			case "message_update": {
				const streamEvent = event.assistantMessageEvent;
				if (streamEvent && streamEvent.type === "text_delta" && typeof streamEvent.delta === "string") {
					emitSanitizedDelta(streamEvent.delta);
				}
				break;
			}
			case "message_end": {
				pendingEsc = "";
				messages.push(event.message);
				if (event.message && event.message.role === "assistant") {
					const text = assistantText(event.message);
					if (text) lastText = text;
					if (sawTextDelta) {
						options.stdout("\n");
					} else if (text) {
						const safe = sanitizeTerminalText(text);
						if (safe) options.stdout(`${safe}\n`);
					}
					sawTextDelta = false;
				}
				break;
			}
			case "tool_execution_start": {
				pendingEsc = "";
				options.stdout(`→ ${sanitizeInlineText(String(event.toolName))} ${compactArgs(event.args)}\n`);
				break;
			}
			case "tool_execution_end": {
				pendingEsc = "";
				const err = "isError" in event && event.isError ? " error" : "";
				options.stdout(`← ${sanitizeInlineText(String(event.toolName))}${err}\n`);
				break;
			}
			case "tool_approval_requested": {
				pendingEsc = "";
				options.stdout(
					`? approve ${sanitizeInlineText(String(event.toolName))} (${sanitizeInlineText(String(event.level))}) ${compactArgs(event.input)}\n`,
				);
				break;
			}
			case "session_outcome": {
				pendingEsc = "";
				if (event.reason !== "completed") {
					options.stdout(`[outcome: ${sanitizeInlineText(String(event.reason))}]\n`);
				}
				break;
			}
			case "audit_status": {
				const pending =
					typeof event.pending === "number" && Number.isFinite(event.pending) && event.pending >= 0
						? String(Math.floor(event.pending))
						: "unknown";
				const safeError = event.lastError ? sanitizeInlineText(String(event.lastError)) : "";
				const detail = safeError ? `: ${safeError}` : "";
				const line =
					event.state === "degraded"
						? `[audit copy degraded, ${pending} entries pending${detail}]\n`
						: "[audit copy caught up]\n";
				(options.stderr ?? options.stdout)(line);
				break;
			}
			default:
				break;
		}
	}

	return {
		handle,
		lastAssistantText: () => lastText,
		transcript: () => messages,
	};
}
