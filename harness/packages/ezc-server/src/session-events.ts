/**
 * Session-event forwarding: AgentSession events → HostFrame stream.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc/rpc-session-events — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import type { AgentSessionEvent } from "@ezcross/ezc-harness";
import type { AgentEvent, ConfirmIssue, HostFrame, QuestionOption, WireMessage } from "@ezcross/ezc-wire";

export const MAX_EVENT_PAYLOAD_BYTES = 512 * 1024;
export const MAX_EVENT_STRING_CHARS = 256_000;
export const MAX_EVENT_DEPTH = 64;
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

/**
 * Stable message id for the event being projected: `"open"` is the id of the message that
 * is being built (its index will be `messages.length`), `"settled"` the id of the message
 * the agent just appended (index `messages.length - 1`). The caller reads `session.messages`
 * at event time; the agent reduces its state before listeners fire.
 */
export type MessageId = (phase: "open" | "settled") => string;

export interface SessionEventError {
	stage: "validate" | "message_id" | "sanitize" | "listener";
	eventType?: string;
	message: string;
	error?: unknown;
}

export interface SessionEventOptions {
	/** Maximum UTF-8 byte length for a single projected payload field (default 512 KiB). */
	maxPayloadBytes?: number;
	/** Maximum character length for a single string inside projected payloads (default 256,000). */
	maxStringChars?: number;
	/** Maximum recursion depth for nested objects/arrays (default 64). */
	maxDepth?: number;
	/** Diagnostic callback invoked on malformed events, payload truncation, or listener exceptions. */
	onError?: (error: SessionEventError) => void;
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function describeError(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function resolveLimit(value: number | undefined, fallback: number): number {
	if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) return fallback;
	return Math.floor(value);
}

function reportError(options: SessionEventOptions | undefined, info: SessionEventError): void {
	if (!options?.onError) return;
	try {
		options.onError(info);
	} catch (callbackError) {
		process.stderr.write(`[session-events] onError callback threw (${info.stage}): ${describeError(callbackError)}\n`);
	}
}

function safeGetProperty(target: object, key: PropertyKey): { ok: true; value: unknown } | { ok: false } {
	try {
		return { ok: true, value: Reflect.get(target, key) };
	} catch {
		return { ok: false };
	}
}

function boundString(text: string, maxChars: number): string {
	if (text.length <= maxChars) return text;
	return `${text.slice(0, maxChars)}…[truncated ${text.length - maxChars} chars]`;
}

function sanitizeJsonValue(
	value: unknown,
	seen: WeakSet<object>,
	depth: number,
	maxDepth: number,
	maxStringChars: number,
): unknown {
	if (value === null || value === undefined) return value;
	switch (typeof value) {
		case "string":
			return boundString(value, maxStringChars);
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
	if (depth >= maxDepth) return "[max-depth]";
	if (seen.has(value)) return "[circular]";

	const maybeToJson = safeGetProperty(value, "toJSON");
	if (maybeToJson.ok && typeof maybeToJson.value === "function") {
		try {
			const serialized = (maybeToJson.value as () => unknown).call(value);
			if (serialized !== value) {
				seen.add(value);
				try {
					return sanitizeJsonValue(serialized, seen, depth + 1, maxDepth, maxStringChars);
				} finally {
					seen.delete(value);
				}
			}
		} catch {
			return "[unreadable]";
		}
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
				const sanitized = sanitizeJsonValue(prop.value, seen, depth + 1, maxDepth, maxStringChars);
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
			const sanitized = sanitizeJsonValue(prop.value, seen, depth + 1, maxDepth, maxStringChars);
			if (sanitized !== undefined) out[key] = sanitized;
		}
		return out;
	} finally {
		seen.delete(value);
	}
}

function sanitizePayload(value: unknown, fieldName: string, eventType: string, options?: SessionEventOptions): unknown {
	const maxPayloadBytes = resolveLimit(options?.maxPayloadBytes, MAX_EVENT_PAYLOAD_BYTES);
	const maxStringChars = resolveLimit(options?.maxStringChars, MAX_EVENT_STRING_CHARS);
	const maxDepth = resolveLimit(options?.maxDepth, MAX_EVENT_DEPTH);
	const sanitized = sanitizeJsonValue(value, new WeakSet<object>(), 0, maxDepth, maxStringChars);
	const encoded = JSON.stringify(sanitized) ?? "null";
	const byteLength = Buffer.byteLength(encoded, "utf8");
	if (byteLength > maxPayloadBytes) {
		reportError(options, {
			stage: "sanitize",
			eventType,
			message: `${eventType}.${fieldName} exceeded ${maxPayloadBytes} bytes (${byteLength} bytes); replaced with truncation marker`,
		});
		return {
			truncated: true,
			field: fieldName,
			byteLength,
			maxBytes: maxPayloadBytes,
		};
	}
	return sanitized;
}

function finiteOrZero(value: unknown): number {
	return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function sanitizeUsage(usage: unknown): Record<string, unknown> | undefined {
	if (!isPlainRecord(usage)) return undefined;
	const costRecord = isPlainRecord(usage.cost) ? usage.cost : {};
	return {
		...usage,
		input: finiteOrZero(usage.input),
		output: finiteOrZero(usage.output),
		cacheRead: finiteOrZero(usage.cacheRead),
		cacheWrite: finiteOrZero(usage.cacheWrite),
		totalTokens: finiteOrZero(usage.totalTokens),
		cost: {
			...costRecord,
			total: finiteOrZero(costRecord.total),
		},
	};
}

/**
 * Copy of `message` carrying `id`, sanitized against cycles, non-finite numbers, prototype keys,
 * and oversized strings. The agent's own message object is left untouched.
 */
export function stamp(message: unknown, id: string, options?: SessionEventOptions): WireMessage {
	if (!isPlainRecord(message)) {
		throw new TypeError("stamp: message must be a plain object");
	}
	if (typeof id !== "string" || id.length === 0) {
		throw new TypeError("stamp: id must be a non-empty string");
	}
	const maxStringChars = resolveLimit(options?.maxStringChars, MAX_EVENT_STRING_CHARS);
	const maxDepth = resolveLimit(options?.maxDepth, MAX_EVENT_DEPTH);
	const sanitized = sanitizeJsonValue(message, new WeakSet<object>(), 0, maxDepth, maxStringChars);
	if (!isPlainRecord(sanitized)) {
		throw new TypeError("stamp: sanitized message is not an object");
	}
	if (Object.hasOwn(message, "timestamp")) {
		sanitized.timestamp = finiteOrZero(message.timestamp);
	}
	if (Object.hasOwn(message, "usage") && message.usage !== undefined) {
		const cleanUsage = sanitizeUsage(sanitized.usage);
		if (cleanUsage) sanitized.usage = cleanUsage;
		else delete sanitized.usage;
	}
	sanitized.id = id;
	return sanitized as unknown as WireMessage;
}

function resolveMessageId(
	messageId: MessageId,
	phase: "open" | "settled",
	eventType: string,
	options?: SessionEventOptions,
): string | undefined {
	try {
		const id = messageId(phase);
		if (typeof id !== "string" || id.length === 0) {
			reportError(options, {
				stage: "message_id",
				eventType,
				message: `messageId("${phase}") returned a non-string or empty id`,
			});
			return undefined;
		}
		return id;
	} catch (error) {
		reportError(options, {
			stage: "message_id",
			eventType,
			message: `messageId("${phase}") threw: ${describeError(error)}`,
			error,
		});
		return undefined;
	}
}

function sanitizeQuestionOptions(raw: unknown, maxStringChars: number): QuestionOption[] | undefined {
	if (!Array.isArray(raw)) return undefined;
	const out: QuestionOption[] = [];
	for (const item of raw) {
		if (!isPlainRecord(item) || typeof item.label !== "string") return undefined;
		const option: QuestionOption = { label: boundString(item.label, maxStringChars) };
		if (typeof item.description === "string") {
			option.description = boundString(item.description, maxStringChars);
		}
		out.push(option);
	}
	return out;
}

function sanitizeConfirmIssues(raw: unknown, maxStringChars: number): ConfirmIssue[] | undefined {
	if (!Array.isArray(raw)) return undefined;
	const out: ConfirmIssue[] = [];
	for (const item of raw) {
		if (!isPlainRecord(item) || typeof item.id !== "string" || typeof item.message !== "string") continue;
		out.push({
			id: boundString(item.id, maxStringChars),
			message: boundString(item.message, maxStringChars),
		});
	}
	return out.length > 0 ? out : undefined;
}

/**
 * Project a harness session event onto one or more host frames.
 * Core agent events carry extra fields (messages, assistantMessageEvent);
 * the wire protocol keeps the handled subset only.
 * Guards malformed, non-finite, cyclic, and oversized payloads cleanly.
 */
export function sessionEventToHostFrames(
	event: AgentSessionEvent,
	messageId: MessageId,
	options?: SessionEventOptions,
): HostFrame[] {
	const rawEvent: unknown = event;
	if (!isPlainRecord(rawEvent) || typeof rawEvent.type !== "string") {
		reportError(options, { stage: "validate", message: "session event must be an object with a string type" });
		return [];
	}

	const maxStringChars = resolveLimit(options?.maxStringChars, MAX_EVENT_STRING_CHARS);

	switch (event.type) {
		case "agent_start":
			return [{ t: "event", event: { type: "agent_start" } }];
		case "agent_end":
			return [{ t: "event", event: { type: "agent_end" } }];
		case "turn_start":
			return [{ t: "event", event: { type: "turn_start" } }];
		case "turn_end":
			return [{ t: "event", event: { type: "turn_end" } }];
		case "message_start":
		case "message_update":
		case "message_end": {
			if (!isPlainRecord(event.message)) {
				reportError(options, { stage: "validate", eventType: event.type, message: `${event.type} missing message object` });
				return [];
			}
			const phase = event.type === "message_end" ? "settled" : "open";
			const id = resolveMessageId(messageId, phase, event.type, options);
			if (!id) return [];
			try {
				return [{ t: "event", event: { type: event.type, message: stamp(event.message, id, options) } }];
			} catch (error) {
				reportError(options, {
					stage: "sanitize",
					eventType: event.type,
					message: `failed to stamp ${event.type}: ${describeError(error)}`,
					error,
				});
				return [];
			}
		}
		case "tool_execution_start": {
			if (typeof event.toolCallId !== "string" || typeof event.toolName !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "tool_execution_start requires string toolCallId and toolName" });
				return [];
			}
			const wire: AgentEvent = {
				type: "tool_execution_start",
				toolCallId: event.toolCallId,
				toolName: event.toolName,
				args: sanitizePayload(event.args, "args", event.type, options),
			};
			if (typeof event.intent === "string") wire.intent = boundString(event.intent, maxStringChars);
			return [{ t: "event", event: wire }];
		}
		case "tool_execution_update": {
			if (typeof event.toolCallId !== "string" || typeof event.toolName !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "tool_execution_update requires string toolCallId and toolName" });
				return [];
			}
			return [
				{
					t: "event",
					event: {
						type: "tool_execution_update",
						toolCallId: event.toolCallId,
						toolName: event.toolName,
						args: sanitizePayload(event.args, "args", event.type, options),
						partialResult: sanitizePayload(event.partialResult, "partialResult", event.type, options),
					},
				},
			];
		}
		case "tool_execution_end": {
			if (typeof event.toolCallId !== "string" || typeof event.toolName !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "tool_execution_end requires string toolCallId and toolName" });
				return [];
			}
			const wire: AgentEvent = {
				type: "tool_execution_end",
				toolCallId: event.toolCallId,
				toolName: event.toolName,
				result: sanitizePayload(event.result, "result", event.type, options),
			};
			if (typeof event.isError === "boolean") wire.isError = event.isError;
			return [{ t: "event", event: wire }];
		}
		case "tool_approval_requested": {
			if (typeof event.toolCallId !== "string" || typeof event.toolName !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "tool_approval_requested requires string toolCallId and toolName" });
				return [];
			}
			const frame: Extract<HostFrame, { t: "approval-request" }> = {
				t: "approval-request",
				id: event.toolCallId,
				toolCallId: event.toolCallId,
				toolName: event.toolName,
				args: sanitizePayload(event.input, "input", event.type, options),
			};
			if (typeof event.level === "string") frame.level = event.level;
			return [frame];
		}
		case "tool_approval_resolved": {
			if (typeof event.toolCallId !== "string" || typeof event.toolName !== "string" || typeof event.approved !== "boolean") {
				reportError(options, { stage: "validate", eventType: event.type, message: "tool_approval_resolved missing required fields" });
				return [];
			}
			const reason = typeof event.reason === "string" ? boundString(event.reason, maxStringChars) : undefined;
			const end: Extract<HostFrame, { t: "approval-end" }> = { t: "approval-end", id: event.toolCallId, approved: event.approved };
			if (reason !== undefined) end.reason = reason;
			return [
				end,
				// Transcript line for every tab.
				{
					t: "event",
					event: {
						type: "notice",
						level: "info",
						message: event.approved
							? `Approved ${event.toolName}`
							: `Denied ${event.toolName}${reason ? `: ${reason}` : ""}`,
						source: "approval",
					},
				},
			];
		}
		case "question_requested": {
			if (typeof event.toolCallId !== "string" || typeof event.question !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "question_requested requires string toolCallId and question" });
				return [];
			}
			const sanitizedOptions = sanitizeQuestionOptions(event.options, maxStringChars);
			if (!sanitizedOptions) {
				reportError(options, { stage: "validate", eventType: event.type, message: "question_requested requires valid options array" });
				return [];
			}
			const frame: Extract<HostFrame, { t: "question-request" }> = {
				t: "question-request",
				id: event.toolCallId,
				question: boundString(event.question, maxStringChars),
				options: sanitizedOptions,
			};
			if (event.recommended !== undefined) {
				if (
					typeof event.recommended === "number" &&
					Number.isInteger(event.recommended) &&
					event.recommended >= 0 &&
					event.recommended < sanitizedOptions.length
				) {
					frame.recommended = event.recommended;
				} else {
					reportError(options, {
						stage: "validate",
						eventType: event.type,
						message: `question_requested.recommended out of range or non-finite: ${String(event.recommended)}`,
					});
				}
			}
			if (event.confirmIssues !== undefined) {
				const issues = sanitizeConfirmIssues(event.confirmIssues, maxStringChars);
				if (issues) frame.confirmIssues = issues;
				else if (!Array.isArray(event.confirmIssues)) {
					reportError(options, { stage: "validate", eventType: event.type, message: "question_requested.confirmIssues must be an array" });
				}
			}
			return [frame];
		}
		case "question_resolved": {
			if (typeof event.toolCallId !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "question_resolved requires string toolCallId" });
				return [];
			}
			return [{ t: "question-end", id: event.toolCallId }];
		}
		case "session_outcome": {
			if (typeof event.reason !== "string" || typeof event.sessionId !== "string") {
				reportError(options, { stage: "validate", eventType: event.type, message: "session_outcome requires string reason and sessionId" });
				return [];
			}
			return [
				{
					t: "outcome",
					outcome: event.reason,
					id: event.sessionId,
				},
			];
		}
		case "audit_status": {
			const degraded = event.state === "degraded";
			const pending =
				typeof event.pending === "number" && Number.isFinite(event.pending) && event.pending >= 0
					? Math.floor(event.pending)
					: 0;
			const lastError = typeof event.lastError === "string" && event.lastError.length > 0
				? boundString(event.lastError, maxStringChars)
				: "";
			const detail = lastError ? `: ${lastError}` : "";
			return [
				{
					t: "event",
					event: {
						type: "notice",
						level: degraded ? "warning" : "info",
						message: degraded
							? `Audit copy degraded (${pending} entries pending)${detail}`
							: "Audit copy caught up",
						source: "audit",
					},
				},
			];
		}
		default: {
			const _exhaustive: never = event;
			const unknownType = String((_exhaustive as { type?: unknown }).type ?? "unknown");
			reportError(options, { stage: "validate", eventType: unknownType, message: `unhandled session event type: ${unknownType}` });
			return [];
		}
	}
}

/**
 * Deliver projected frames to every listener in order, isolating any listener exception so
 * subsequent listeners and frames still run and failures are reported via `onError`.
 */
export function dispatchHostFrames(
	frames: readonly HostFrame[],
	listeners: Iterable<(frame: HostFrame) => void>,
	onError?: (error: SessionEventError) => void,
): { delivered: number; failed: number } {
	const snapshot = [...listeners];
	let delivered = 0;
	let failed = 0;
	for (const frame of frames) {
		for (const listener of snapshot) {
			try {
				listener(frame);
				delivered += 1;
			} catch (error) {
				failed += 1;
				reportError(onError ? { onError } : undefined, {
					stage: "listener",
					eventType: frame.t,
					message: `host frame listener threw for "${frame.t}": ${describeError(error)}`,
					error,
				});
			}
		}
	}
	return { delivered, failed };
}

/** Project one session event and deliver all resulting frames with full listener isolation. */
export function forwardSessionEvent(
	event: AgentSessionEvent,
	messageId: MessageId,
	listeners: Iterable<(frame: HostFrame) => void>,
	options?: SessionEventOptions,
): { frames: HostFrame[]; delivered: number; failed: number } {
	const frames = sessionEventToHostFrames(event, messageId, options);
	const { delivered, failed } = dispatchHostFrames(frames, listeners, options?.onError);
	return { frames, delivered, failed };
}
