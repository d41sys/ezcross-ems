/**
 * Encode/decode and runtime validation for ezc-wire frames.
 *
 * Design adapted from oh-my-pi (omp) packages/wire boundary conventions — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-wire; no omp source copied verbatim.
 *
 * omp wire is types-only (seal/open lives in collab). EMS adds strict JSON
 * validation here so WebSocket/stdio boundaries reject malformed traffic.
 */

import {
	type ActiveToolCall,
	type AgentEvent,
	type AssistantContent,
	type ClientFrame,
	type ConfirmIssue,
	type HostFrame,
	type ImageContent,
	type QuestionOption,
	type SessionState,
	type StopReason,
	type WireFrame,
	type WireMessage,
	WIRE_PROTO,
} from "./types.ts";
export type DecodeErrorCode =
	| "not_object"
	| "missing_tag"
	| "unknown_frame"
	| "malformed"
	| "invalid_json"
	| "proto_mismatch";

export class WireDecodeError extends Error {
	readonly code: DecodeErrorCode;
	readonly detail?: unknown;

	constructor(code: DecodeErrorCode, message: string, detail?: unknown) {
		super(message);
		this.name = "WireDecodeError";
		this.code = code;
		this.detail = detail;
	}
}

export type DecodeResult<T> = { ok: true; frame: T } | { ok: false; error: WireDecodeError };

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isString(value: unknown): value is string {
	return typeof value === "string";
}

function isNumber(value: unknown): value is number {
	return typeof value === "number" && Number.isFinite(value);
}

function isBoolean(value: unknown): value is boolean {
	return typeof value === "boolean";
}


function requireProto(value: unknown, tag: string): number {
	if (!isNumber(value)) {
		throw new WireDecodeError("malformed", `${tag}: proto must be a number`);
	}
	if (value !== WIRE_PROTO) {
		throw new WireDecodeError(
			"proto_mismatch",
			`${tag}: unsupported proto ${value} (expected ${WIRE_PROTO})`,
			{ got: value, expected: WIRE_PROTO },
		);
	}
	return value;
}

function parseImageContent(value: unknown, path: string): ImageContent {
	if (!isRecord(value) || value.type !== "image") {
		throw new WireDecodeError("malformed", `${path}: expected image content`);
	}
	if (!isString(value.data) || !isString(value.mimeType)) {
		throw new WireDecodeError("malformed", `${path}: image requires data and mimeType strings`);
	}
	return { type: "image", data: value.data, mimeType: value.mimeType };
}

function parseImages(value: unknown, path: string): ImageContent[] | undefined {
	if (value === undefined) return undefined;
	if (!Array.isArray(value)) {
		throw new WireDecodeError("malformed", `${path}: images must be an array`);
	}
	return value.map((item, i) => parseImageContent(item, `${path}[${i}]`));
}

function parseTextOrImageContent(
	value: unknown,
	path: string,
): { type: "text"; text: string } | ImageContent {
	if (!isRecord(value) || !isString(value.type)) {
		throw new WireDecodeError("malformed", `${path}: content block requires type`);
	}
	if (value.type === "text") {
		if (!isString(value.text)) {
			throw new WireDecodeError("malformed", `${path}: text block requires text string`);
		}
		return { type: "text", text: value.text };
	}
	if (value.type === "image") {
		return parseImageContent(value, path);
	}
	throw new WireDecodeError("malformed", `${path}: unsupported content type ${String(value.type)}`);
}

function parseAssistantContent(value: unknown, path: string): AssistantContent {
	if (!isRecord(value) || !isString(value.type)) {
		throw new WireDecodeError("malformed", `${path}: content block requires type`);
	}
	if (value.type === "text") {
		if (!isString(value.text)) {
			throw new WireDecodeError("malformed", `${path}: text block requires text string`);
		}
		return { type: "text", text: value.text };
	}
	if (value.type === "thinking") {
		if (!isString(value.thinking)) {
			throw new WireDecodeError("malformed", `${path}: thinking block requires thinking string`);
		}
		return { type: "thinking", thinking: value.thinking };
	}
	if (value.type === "toolCall") {
		if (!isString(value.id) || !isString(value.name) || !isRecord(value.arguments)) {
			throw new WireDecodeError("malformed", `${path}: toolCall requires id, name, arguments`);
		}
		const block: AssistantContent = {
			type: "toolCall",
			id: value.id,
			name: value.name,
			arguments: value.arguments,
		};
		if (value.intent !== undefined) {
			if (!isString(value.intent)) {
				throw new WireDecodeError("malformed", `${path}: intent must be string`);
			}
			block.intent = value.intent;
		}
		return block;
	}
	throw new WireDecodeError("malformed", `${path}: unsupported assistant content type ${String(value.type)}`);
}

function parseUserContent(
	value: unknown,
	path: string,
): string | Array<{ type: "text"; text: string } | ImageContent> {
	if (isString(value)) return value;
	if (!Array.isArray(value)) {
		throw new WireDecodeError("malformed", `${path}: user content must be string or array`);
	}
	return value.map((item, i) => parseTextOrImageContent(item, `${path}[${i}]`));
}

const STOP_REASONS = new Set(["stop", "length", "toolUse", "error", "aborted"]);

function parseWireMessage(value: unknown, path: string): WireMessage {
	if (!isRecord(value) || !isString(value.role)) {
		throw new WireDecodeError("malformed", `${path}: message requires role`);
	}
	if (!isNumber(value.timestamp)) {
		throw new WireDecodeError("malformed", `${path}: message requires timestamp number`);
	}

	if (value.role === "user") {
		const message: WireMessage = {
			role: "user",
			content: parseUserContent(value.content, `${path}.content`),
			timestamp: value.timestamp,
		};
		if (value.synthetic !== undefined) {
			if (!isBoolean(value.synthetic)) {
				throw new WireDecodeError("malformed", `${path}: synthetic must be boolean`);
			}
			message.synthetic = value.synthetic;
		}
		if (value.id !== undefined) {
			if (!isString(value.id)) throw new WireDecodeError("malformed", `${path}: id must be string`);
			message.id = value.id;
		}
		return message;
	}

	if (value.role === "assistant") {
		if (!Array.isArray(value.content)) {
			throw new WireDecodeError("malformed", `${path}: assistant content must be array`);
		}
		if (!isString(value.model)) {
			throw new WireDecodeError("malformed", `${path}: assistant requires model string`);
		}
		if (!isString(value.stopReason) || !STOP_REASONS.has(value.stopReason)) {
			throw new WireDecodeError("malformed", `${path}: invalid stopReason`);
		}
		const stopReason = value.stopReason as StopReason;
		const message: WireMessage = {
			role: "assistant",
			content: value.content.map((item, i) => parseAssistantContent(item, `${path}.content[${i}]`)),
			model: value.model,
			stopReason,
			timestamp: value.timestamp,
		};
		if (value.errorMessage !== undefined) {
			if (!isString(value.errorMessage)) {
				throw new WireDecodeError("malformed", `${path}: errorMessage must be string`);
			}
			message.errorMessage = value.errorMessage;
		}
		if (value.id !== undefined) {
			if (!isString(value.id)) throw new WireDecodeError("malformed", `${path}: id must be string`);
			message.id = value.id;
		}
		if (value.usage !== undefined) {
			if (!isRecord(value.usage)) {
				throw new WireDecodeError("malformed", `${path}: usage must be object`);
			}
			const u = value.usage;
			if (
				!isNumber(u.input) ||
				!isNumber(u.output) ||
				!isNumber(u.cacheRead) ||
				!isNumber(u.cacheWrite) ||
				!isNumber(u.totalTokens) ||
				!isRecord(u.cost) ||
				!isNumber(u.cost.total)
			) {
				throw new WireDecodeError("malformed", `${path}: usage fields invalid`);
			}
			message.usage = {
				input: u.input,
				output: u.output,
				cacheRead: u.cacheRead,
				cacheWrite: u.cacheWrite,
				totalTokens: u.totalTokens,
				cost: { total: u.cost.total },
			};
		}
		return message;
	}

	if (value.role === "toolResult") {
		if (!isString(value.toolCallId) || !isString(value.toolName)) {
			throw new WireDecodeError("malformed", `${path}: toolResult requires toolCallId and toolName`);
		}
		if (!Array.isArray(value.content)) {
			throw new WireDecodeError("malformed", `${path}: toolResult content must be array`);
		}
		if (!isBoolean(value.isError)) {
			throw new WireDecodeError("malformed", `${path}: isError must be boolean`);
		}
		const message: WireMessage = {
			role: "toolResult",
			toolCallId: value.toolCallId,
			toolName: value.toolName,
			content: value.content.map((item, i) => parseTextOrImageContent(item, `${path}.content[${i}]`)),
			isError: value.isError,
			timestamp: value.timestamp,
		};
		if (value.details !== undefined) message.details = value.details;
		if (value.id !== undefined) {
			if (!isString(value.id)) throw new WireDecodeError("malformed", `${path}: id must be string`);
			message.id = value.id;
		}
		return message;
	}

	throw new WireDecodeError("malformed", `${path}: unknown message role ${value.role}`);
}

function parseAgentEvent(value: unknown, path: string): AgentEvent {
	if (!isRecord(value) || !isString(value.type)) {
		throw new WireDecodeError("malformed", `${path}: event requires type string`);
	}

	switch (value.type) {
		case "agent_start":
		case "agent_end":
		case "turn_start":
		case "turn_end":
			return { type: value.type };

		case "message_start":
		case "message_update":
		case "message_end":
			return {
				type: value.type,
				message: parseWireMessage(value.message, `${path}.message`),
			};

		case "tool_execution_start": {
			if (!isString(value.toolCallId) || !isString(value.toolName)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_start requires toolCallId, toolName`);
			}
			const ev: AgentEvent = {
				type: "tool_execution_start",
				toolCallId: value.toolCallId,
				toolName: value.toolName,
				args: value.args,
			};
			if (value.intent !== undefined) {
				if (!isString(value.intent)) {
					throw new WireDecodeError("malformed", `${path}: intent must be string`);
				}
				ev.intent = value.intent;
			}
			return ev;
		}

		case "tool_execution_update": {
			if (!isString(value.toolCallId) || !isString(value.toolName)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_update requires toolCallId, toolName`);
			}
			if (!("partialResult" in value)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_update requires partialResult`);
			}
			return {
				type: "tool_execution_update",
				toolCallId: value.toolCallId,
				toolName: value.toolName,
				args: value.args,
				partialResult: value.partialResult,
			};
		}

		case "tool_execution_end": {
			if (!isString(value.toolCallId) || !isString(value.toolName)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_end requires toolCallId, toolName`);
			}
			if (!("result" in value)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_end requires result`);
			}
			const ev: AgentEvent = {
				type: "tool_execution_end",
				toolCallId: value.toolCallId,
				toolName: value.toolName,
				result: value.result,
			};
			if (value.isError !== undefined) {
				if (!isBoolean(value.isError)) {
					throw new WireDecodeError("malformed", `${path}: isError must be boolean`);
				}
				ev.isError = value.isError;
			}
			return ev;
		}

		case "notice": {
			if (value.level !== "info" && value.level !== "warning" && value.level !== "error") {
				throw new WireDecodeError("malformed", `${path}: notice level invalid`);
			}
			if (!isString(value.message)) {
				throw new WireDecodeError("malformed", `${path}: notice requires message string`);
			}
			const ev: AgentEvent = { type: "notice", level: value.level, message: value.message };
			if (value.source !== undefined) {
				if (!isString(value.source)) {
					throw new WireDecodeError("malformed", `${path}: source must be string`);
				}
				ev.source = value.source;
			}
			return ev;
		}

		default:
			// omp: unknown event variants are skipped by consumers. At the wire
			// boundary we reject so callers never treat garbage as a known event.
			throw new WireDecodeError("unknown_frame", `${path}: unknown agent event type ${value.type}`, value.type);
	}
}

function parseSessionState(value: unknown, path: string): SessionState {
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: state must be object`);
	}
	if (!isBoolean(value.isStreaming) || !isNumber(value.queuedMessageCount)) {
		throw new WireDecodeError("malformed", `${path}: requires isStreaming and queuedMessageCount`);
	}
	const state: SessionState = {
		isStreaming: value.isStreaming,
		queuedMessageCount: value.queuedMessageCount,
	};
	if (value.sessionName !== undefined) {
		if (!isString(value.sessionName)) throw new WireDecodeError("malformed", `${path}: sessionName must be string`);
		state.sessionName = value.sessionName;
	}
	if (value.sessionId !== undefined) {
		if (!isString(value.sessionId)) throw new WireDecodeError("malformed", `${path}: sessionId must be string`);
		state.sessionId = value.sessionId;
	}
	if (value.cwd !== undefined) {
		if (!isString(value.cwd)) throw new WireDecodeError("malformed", `${path}: cwd must be string`);
		state.cwd = value.cwd;
	}
	if (value.thinkingLevel !== undefined) {
		if (!isString(value.thinkingLevel)) {
			throw new WireDecodeError("malformed", `${path}: thinkingLevel must be string`);
		}
		state.thinkingLevel = value.thinkingLevel;
	}
	if (value.isAborting !== undefined) {
		if (!isBoolean(value.isAborting)) throw new WireDecodeError("malformed", `${path}: isAborting must be boolean`);
		state.isAborting = value.isAborting;
	}
	if (value.model !== undefined) {
		if (!isRecord(value.model)) throw new WireDecodeError("malformed", `${path}: model must be object`);
		const m = value.model;
		if (!isString(m.id) || !isString(m.name) || !isString(m.provider)) {
			throw new WireDecodeError("malformed", `${path}: model requires id, name, provider`);
		}
		if (!(m.contextWindow === null || isNumber(m.contextWindow))) {
			throw new WireDecodeError("malformed", `${path}: model.contextWindow must be number or null`);
		}
		state.model = {
			id: m.id,
			name: m.name,
			provider: m.provider,
			contextWindow: m.contextWindow as number | null,
		};
	}
	if (value.contextUsage !== undefined) {
		if (!isRecord(value.contextUsage)) {
			throw new WireDecodeError("malformed", `${path}: contextUsage must be object`);
		}
		const c = value.contextUsage;
		const numOrNull = (v: unknown) => v === null || isNumber(v);
		if (!numOrNull(c.tokens) || !numOrNull(c.contextWindow) || !numOrNull(c.percent)) {
			throw new WireDecodeError("malformed", `${path}: contextUsage fields must be number or null`);
		}
		state.contextUsage = {
			tokens: c.tokens as number | null,
			contextWindow: c.contextWindow as number | null,
			percent: c.percent as number | null,
		};
	}
	return state;
}

function parseActiveTool(value: unknown, path: string): ActiveToolCall {
	if (!isRecord(value) || !isString(value.toolCallId) || !isString(value.toolName)) {
		throw new WireDecodeError("malformed", `${path}: requires toolCallId, toolName`);
	}
	const tool: ActiveToolCall = { toolCallId: value.toolCallId, toolName: value.toolName, args: value.args };
	if (value.intent !== undefined) {
		if (!isString(value.intent)) throw new WireDecodeError("malformed", `${path}: intent must be string`);
		tool.intent = value.intent;
	}
	return tool;
}

function parseQuestionOptions(value: unknown, path: string): QuestionOption[] {
	if (!Array.isArray(value)) throw new WireDecodeError("malformed", `${path} must be an array`);
	return value.map((item, i) => {
		if (!isRecord(item) || !isString(item.label)) {
			throw new WireDecodeError("malformed", `${path}[${i}] requires label string`);
		}
		const option: QuestionOption = { label: item.label };
		if (item.description !== undefined) {
			if (!isString(item.description)) throw new WireDecodeError("malformed", `${path}[${i}].description must be string`);
			option.description = item.description;
		}
		return option;
	});
}

function parseConfirmIssues(value: unknown, path: string): ConfirmIssue[] {
	if (!Array.isArray(value)) throw new WireDecodeError("malformed", `${path} must be an array`);
	return value.map((item, i) => {
		if (!isRecord(item) || !isString(item.id) || !isString(item.message)) {
			throw new WireDecodeError("malformed", `${path}[${i}] requires id and message strings`);
		}
		return { id: item.id, message: item.message };
	});
}

function parseHostFrame(raw: Record<string, unknown>): HostFrame {
	const t = raw.t;
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "host frame missing t");
	}

	switch (t) {
		case "welcome": {
			const proto = requireProto(raw.proto, "welcome");
			const frame: HostFrame = { t: "welcome", proto };
			if (raw.state !== undefined) frame.state = parseSessionState(raw.state, "welcome.state");
			if (raw.sessionId !== undefined) {
				if (!isString(raw.sessionId)) {
					throw new WireDecodeError("malformed", "welcome.sessionId must be string");
				}
				frame.sessionId = raw.sessionId;
			}
			return frame;
		}
		case "event":
			return { t: "event", event: parseAgentEvent(raw.event, "event.event") };
		case "state":
			return { t: "state", state: parseSessionState(raw.state, "state.state") };
		case "approval-request": {
			if (!isString(raw.id) || !isString(raw.toolCallId) || !isString(raw.toolName)) {
				throw new WireDecodeError(
					"malformed",
					"approval-request requires id, toolCallId, toolName strings",
				);
			}
			if (!("args" in raw)) {
				throw new WireDecodeError("malformed", "approval-request requires args");
			}
			const frame: HostFrame = {
				t: "approval-request",
				id: raw.id,
				toolCallId: raw.toolCallId,
				toolName: raw.toolName,
				args: raw.args,
			};
			if (raw.level !== undefined) {
				if (!isString(raw.level)) throw new WireDecodeError("malformed", "approval-request.level must be string");
				frame.level = raw.level;
			}
			if (raw.intent !== undefined) {
				if (!isString(raw.intent)) throw new WireDecodeError("malformed", "approval-request.intent must be string");
				frame.intent = raw.intent;
			}
			return frame;
		}
		case "outcome": {
			if (!isString(raw.outcome)) {
				throw new WireDecodeError("malformed", "outcome requires outcome string");
			}
			const frame: HostFrame = { t: "outcome", outcome: raw.outcome };
			if (raw.id !== undefined) {
				if (!isString(raw.id)) throw new WireDecodeError("malformed", "outcome.id must be string");
				frame.id = raw.id;
			}
			if (raw.toolCallId !== undefined) {
				if (!isString(raw.toolCallId)) {
					throw new WireDecodeError("malformed", "outcome.toolCallId must be string");
				}
				frame.toolCallId = raw.toolCallId;
			}
			if (raw.toolName !== undefined) {
				if (!isString(raw.toolName)) throw new WireDecodeError("malformed", "outcome.toolName must be string");
				frame.toolName = raw.toolName;
			}
			if (raw.data !== undefined) frame.data = raw.data;
			if (raw.units !== undefined) frame.units = raw.units;
			if (raw.hint !== undefined) {
				if (!isString(raw.hint)) throw new WireDecodeError("malformed", "outcome.hint must be string");
				frame.hint = raw.hint;
			}
			return frame;
		}
		case "approval-end": {
			if (!isString(raw.id) || !isBoolean(raw.approved)) {
				throw new WireDecodeError("malformed", "approval-end requires id string and approved boolean");
			}
			const frame: HostFrame = { t: "approval-end", id: raw.id, approved: raw.approved };
			if (raw.reason !== undefined) {
				if (!isString(raw.reason)) throw new WireDecodeError("malformed", "approval-end.reason must be string");
				frame.reason = raw.reason;
			}
			return frame;
		}
		case "question-request": {
			if (!isString(raw.id) || !isString(raw.question)) {
				throw new WireDecodeError("malformed", "question-request requires id and question strings");
			}
			const frame: HostFrame = {
				t: "question-request",
				id: raw.id,
				question: raw.question,
				options: parseQuestionOptions(raw.options, "question-request.options"),
			};
			if (raw.recommended !== undefined) {
				if (!isNumber(raw.recommended)) throw new WireDecodeError("malformed", "question-request.recommended must be a number");
				frame.recommended = raw.recommended;
			}
			if (raw.confirmIssues !== undefined) {
				frame.confirmIssues = parseConfirmIssues(raw.confirmIssues, "question-request.confirmIssues");
			}
			return frame;
		}
		case "question-end": {
			if (!isString(raw.id)) throw new WireDecodeError("malformed", "question-end requires id string");
			return { t: "question-end", id: raw.id };
		}
		case "snapshot": {
			if (!isString(raw.sessionId) || !isBoolean(raw.isStreaming)) {
				throw new WireDecodeError("malformed", "snapshot requires sessionId string and isStreaming boolean");
			}
			if (!Array.isArray(raw.messages) || !Array.isArray(raw.activeTools)) {
				throw new WireDecodeError("malformed", "snapshot requires messages and activeTools arrays");
			}
			const frame: HostFrame = {
				t: "snapshot",
				sessionId: raw.sessionId,
				isStreaming: raw.isStreaming,
				messages: raw.messages.map((m, i) => parseWireMessage(m, `snapshot.messages[${i}]`)),
				activeTools: raw.activeTools.map((tool, i) => parseActiveTool(tool, `snapshot.activeTools[${i}]`)),
			};
			if (raw.stream !== undefined) frame.stream = parseWireMessage(raw.stream, "snapshot.stream");
			return frame;
		}
		case "error": {
			if (!isString(raw.message)) {
				throw new WireDecodeError("malformed", "error requires message string");
			}
			const frame: HostFrame = { t: "error", message: raw.message };
			if (raw.code !== undefined) {
				if (!isString(raw.code)) throw new WireDecodeError("malformed", "error.code must be string");
				frame.code = raw.code;
			}
			return frame;
		}
		case "bye": {
			const frame: HostFrame = { t: "bye" };
			if (raw.reason !== undefined) {
				if (!isString(raw.reason)) throw new WireDecodeError("malformed", "bye.reason must be string");
				frame.reason = raw.reason;
			}
			return frame;
		}
		default:
			throw new WireDecodeError("unknown_frame", `unknown host frame t=${t}`, t);
	}
}

function parseClientFrame(raw: Record<string, unknown>): ClientFrame {
	const t = raw.t;
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "client frame missing t");
	}

	switch (t) {
		case "hello": {
			const proto = requireProto(raw.proto, "hello");
			const frame: ClientFrame = { t: "hello", proto };
			if (raw.name !== undefined) {
				if (!isString(raw.name)) throw new WireDecodeError("malformed", "hello.name must be string");
				frame.name = raw.name;
			}
			if (raw.ticket !== undefined) {
				if (!isString(raw.ticket)) throw new WireDecodeError("malformed", "hello.ticket must be string");
				frame.ticket = raw.ticket;
			}
			return frame;
		}
		case "prompt": {
			if (!isString(raw.text)) throw new WireDecodeError("malformed", "prompt requires text string");
			const frame: ClientFrame = { t: "prompt", text: raw.text };
			const images = parseImages(raw.images, "prompt.images");
			if (images) frame.images = images;
			return frame;
		}
		case "approve": {
			if (!isString(raw.id)) throw new WireDecodeError("malformed", "approve requires id string");
			return { t: "approve", id: raw.id };
		}
		case "deny": {
			if (!isString(raw.id)) throw new WireDecodeError("malformed", "deny requires id string");
			const frame: ClientFrame = { t: "deny", id: raw.id };
			if (raw.reason !== undefined) {
				if (!isString(raw.reason)) throw new WireDecodeError("malformed", "deny.reason must be string");
				frame.reason = raw.reason;
			}
			return frame;
		}
		case "answer": {
			if (!isString(raw.id)) throw new WireDecodeError("malformed", "answer requires id string");
			if (raw.selected !== undefined && !isString(raw.selected)) {
				throw new WireDecodeError("malformed", "answer.selected must be string");
			}
			if (raw.custom !== undefined && !isString(raw.custom)) {
				throw new WireDecodeError("malformed", "answer.custom must be string");
			}
			if ((raw.selected === undefined) === (raw.custom === undefined)) {
				throw new WireDecodeError("malformed", "answer requires exactly one of selected or custom");
			}
			const frame: ClientFrame = { t: "answer", id: raw.id };
			if (raw.selected !== undefined) frame.selected = raw.selected;
			if (raw.custom !== undefined) frame.custom = raw.custom;
			return frame;
		}
		case "abort":
			return { t: "abort" };
		case "steer": {
			if (!isString(raw.text)) throw new WireDecodeError("malformed", "steer requires text string");
			const frame: ClientFrame = { t: "steer", text: raw.text };
			const images = parseImages(raw.images, "steer.images");
			if (images) frame.images = images;
			return frame;
		}
		case "followUp": {
			if (!isString(raw.text)) throw new WireDecodeError("malformed", "followUp requires text string");
			const frame: ClientFrame = { t: "followUp", text: raw.text };
			const images = parseImages(raw.images, "followUp.images");
			if (images) frame.images = images;
			return frame;
		}
		case "new_session":
			return { t: "new_session" };
		default:
			throw new WireDecodeError("unknown_frame", `unknown client frame t=${t}`, t);
	}
}

const HOST_TAGS = new Set([
	"welcome",
	"event",
	"state",
	"approval-request",
	"approval-end",
	"question-request",
	"question-end",
	"snapshot",
	"outcome",
	"error",
	"bye",
]);

const CLIENT_TAGS = new Set(["hello", "prompt", "approve", "deny", "answer", "abort", "steer", "followUp", "new_session"]);

/**
 * Encode a frame to a JSON string (no trailing newline).
 * @throws Error when the value is not JSON-serializable.
 */
export function encodeFrame(frame: WireFrame): string {
	return JSON.stringify(frame);
}

/**
 * Decode a host frame from a parsed JSON value or JSON string.
 * Unknown `t` values and malformed payloads throw {@link WireDecodeError}.
 */
export function decodeHostFrame(input: unknown): HostFrame {
	const value = typeof input === "string" ? parseJson(input) : input;
	if (!isRecord(value)) {
		throw new WireDecodeError("not_object", "host frame must be a JSON object");
	}
	if (!isString(value.t)) {
		throw new WireDecodeError("missing_tag", "host frame missing t");
	}
	if (!HOST_TAGS.has(value.t)) {
		throw new WireDecodeError("unknown_frame", `unknown host frame t=${value.t}`, value.t);
	}
	return parseHostFrame(value);
}

/**
 * Decode a client frame from a parsed JSON value or JSON string.
 */
export function decodeClientFrame(input: unknown): ClientFrame {
	const value = typeof input === "string" ? parseJson(input) : input;
	if (!isRecord(value)) {
		throw new WireDecodeError("not_object", "client frame must be a JSON object");
	}
	if (!isString(value.t)) {
		throw new WireDecodeError("missing_tag", "client frame missing t");
	}
	if (!CLIENT_TAGS.has(value.t)) {
		throw new WireDecodeError("unknown_frame", `unknown client frame t=${value.t}`, value.t);
	}
	return parseClientFrame(value);
}

/**
 * Decode any wire frame (host or client). Direction is inferred from `t`.
 */
export function decodeFrame(input: unknown): WireFrame {
	const value = typeof input === "string" ? parseJson(input) : input;
	if (!isRecord(value)) {
		throw new WireDecodeError("not_object", "frame must be a JSON object");
	}
	if (!isString(value.t)) {
		throw new WireDecodeError("missing_tag", "frame missing t");
	}
	if (HOST_TAGS.has(value.t)) return parseHostFrame(value);
	if (CLIENT_TAGS.has(value.t)) return parseClientFrame(value);
	throw new WireDecodeError("unknown_frame", `unknown frame t=${value.t}`, value.t);
}

/** Non-throwing host decode. */
export function tryDecodeHostFrame(input: unknown): DecodeResult<HostFrame> {
	try {
		return { ok: true, frame: decodeHostFrame(input) };
	} catch (err) {
		return { ok: false, error: asDecodeError(err) };
	}
}

/** Non-throwing client decode. */
export function tryDecodeClientFrame(input: unknown): DecodeResult<ClientFrame> {
	try {
		return { ok: true, frame: decodeClientFrame(input) };
	} catch (err) {
		return { ok: false, error: asDecodeError(err) };
	}
}

/** Non-throwing any-direction decode. */
export function tryDecodeFrame(input: unknown): DecodeResult<WireFrame> {
	try {
		return { ok: true, frame: decodeFrame(input) };
	} catch (err) {
		return { ok: false, error: asDecodeError(err) };
	}
}

function parseJson(text: string): unknown {
	try {
		return JSON.parse(text) as unknown;
	} catch (err) {
		throw new WireDecodeError("invalid_json", "invalid JSON", err);
	}
}

function asDecodeError(err: unknown): WireDecodeError {
	if (err instanceof WireDecodeError) return err;
	return new WireDecodeError("malformed", err instanceof Error ? err.message : String(err), err);
}

/** Type guard helpers exported for tests and call sites. */
export function isHostFrameTag(t: string): boolean {
	return HOST_TAGS.has(t);
}

export function isClientFrameTag(t: string): boolean {
	return CLIENT_TAGS.has(t);
}
