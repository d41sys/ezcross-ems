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
	type ReasoningLevel,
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

function isInteger(value: unknown): value is number {
	return typeof value === "number" && Number.isInteger(value);
}

function isNumberOrNull(value: unknown): value is number | null {
	return value === null || isNumber(value);
}

function isBoolean(value: unknown): value is boolean {
	return typeof value === "boolean";
}

function own(record: Record<string, unknown>, key: string): unknown {
	return Object.hasOwn(record, key) ? record[key] : undefined;
}

const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function sanitizeRecord(
	record: Record<string, unknown>,
	ancestors: Set<object> = new Set(),
): Record<string, unknown> {
	if (ancestors.has(record)) {
		throw new WireDecodeError("malformed", "cyclic object in wire payload");
	}
	ancestors.add(record);
	try {
		const out: Record<string, unknown> = {};
		for (const key of Object.keys(record)) {
			if (FORBIDDEN_KEYS.has(key)) continue;
			out[key] = sanitizeUnknown(record[key], ancestors);
		}
		return out;
	} finally {
		ancestors.delete(record);
	}
}

function sanitizeUnknown(value: unknown, ancestors: Set<object> = new Set()): unknown {
	if (Array.isArray(value)) {
		if (ancestors.has(value)) {
			throw new WireDecodeError("malformed", "cyclic array in wire payload");
		}
		ancestors.add(value);
		try {
			return value.map((item) => sanitizeUnknown(item, ancestors));
		} finally {
			ancestors.delete(value);
		}
	}
	if (isRecord(value)) {
		return sanitizeRecord(value, ancestors);
	}
	return value;
}

function requireProto(value: unknown, tag: string): number {
	if (!isInteger(value)) {
		throw new WireDecodeError("malformed", `${tag}: proto must be an integer`);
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
	if (!isRecord(value) || own(value, "type") !== "image") {
		throw new WireDecodeError("malformed", `${path}: expected image content`);
	}
	const data = own(value, "data");
	const mimeType = own(value, "mimeType");
	if (!isString(data) || !isString(mimeType)) {
		throw new WireDecodeError("malformed", `${path}: image requires data and mimeType strings`);
	}
	return { type: "image", data, mimeType };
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
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: content block requires type`);
	}
	const type = own(value, "type");
	if (!isString(type)) {
		throw new WireDecodeError("malformed", `${path}: content block requires type`);
	}
	if (type === "text") {
		const text = own(value, "text");
		if (!isString(text)) {
			throw new WireDecodeError("malformed", `${path}: text block requires text string`);
		}
		return { type: "text", text };
	}
	if (type === "image") {
		return parseImageContent(value, path);
	}
	throw new WireDecodeError("malformed", `${path}: unsupported content type ${type}`);
}

function parseAssistantContent(value: unknown, path: string): AssistantContent {
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: content block requires type`);
	}
	const type = own(value, "type");
	if (!isString(type)) {
		throw new WireDecodeError("malformed", `${path}: content block requires type`);
	}
	if (type === "text") {
		const text = own(value, "text");
		if (!isString(text)) {
			throw new WireDecodeError("malformed", `${path}: text block requires text string`);
		}
		return { type: "text", text };
	}
	if (type === "thinking") {
		const thinking = own(value, "thinking");
		if (!isString(thinking)) {
			throw new WireDecodeError("malformed", `${path}: thinking block requires thinking string`);
		}
		return { type: "thinking", thinking };
	}
	if (type === "toolCall") {
		const id = own(value, "id");
		const name = own(value, "name");
		const args = own(value, "arguments");
		if (!isString(id) || !isString(name) || !isRecord(args)) {
			throw new WireDecodeError("malformed", `${path}: toolCall requires id, name, arguments`);
		}
		const block: AssistantContent = {
			type: "toolCall",
			id,
			name,
			arguments: sanitizeRecord(args),
		};
		const intent = own(value, "intent");
		if (intent !== undefined) {
			if (!isString(intent)) {
				throw new WireDecodeError("malformed", `${path}: intent must be string`);
			}
			block.intent = intent;
		}
		return block;
	}
	throw new WireDecodeError("malformed", `${path}: unsupported assistant content type ${type}`);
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

const STOP_REASONS = new Set<StopReason>(["stop", "length", "toolUse", "error", "aborted"]);

function isStopReason(value: unknown): value is StopReason {
	return isString(value) && STOP_REASONS.has(value as StopReason);
}

function parseWireMessage(value: unknown, path: string): WireMessage {
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: message requires role`);
	}
	const role = own(value, "role");
	if (!isString(role)) {
		throw new WireDecodeError("malformed", `${path}: message requires role`);
	}
	const timestamp = own(value, "timestamp");
	if (!isNumber(timestamp)) {
		throw new WireDecodeError("malformed", `${path}: message requires timestamp number`);
	}

	if (role === "user") {
		const message: WireMessage = {
			role: "user",
			content: parseUserContent(own(value, "content"), `${path}.content`),
			timestamp,
		};
		const synthetic = own(value, "synthetic");
		if (synthetic !== undefined) {
			if (!isBoolean(synthetic)) {
				throw new WireDecodeError("malformed", `${path}: synthetic must be boolean`);
			}
			message.synthetic = synthetic;
		}
		const id = own(value, "id");
		if (id !== undefined) {
			if (!isString(id)) throw new WireDecodeError("malformed", `${path}: id must be string`);
			message.id = id;
		}
		return message;
	}

	if (role === "assistant") {
		const content = own(value, "content");
		if (!Array.isArray(content)) {
			throw new WireDecodeError("malformed", `${path}: assistant content must be array`);
		}
		const model = own(value, "model");
		if (!isString(model)) {
			throw new WireDecodeError("malformed", `${path}: assistant requires model string`);
		}
		const stopReason = own(value, "stopReason");
		if (!isStopReason(stopReason)) {
			throw new WireDecodeError("malformed", `${path}: invalid stopReason`);
		}
		const message: WireMessage = {
			role: "assistant",
			content: content.map((item, i) => parseAssistantContent(item, `${path}.content[${i}]`)),
			model,
			stopReason,
			timestamp,
		};
		const errorMessage = own(value, "errorMessage");
		if (errorMessage !== undefined) {
			if (!isString(errorMessage)) {
				throw new WireDecodeError("malformed", `${path}: errorMessage must be string`);
			}
			message.errorMessage = errorMessage;
		}
		const id = own(value, "id");
		if (id !== undefined) {
			if (!isString(id)) throw new WireDecodeError("malformed", `${path}: id must be string`);
			message.id = id;
		}
		const usage = own(value, "usage");
		if (usage !== undefined) {
			if (!isRecord(usage)) {
				throw new WireDecodeError("malformed", `${path}: usage must be object`);
			}
			const input = own(usage, "input");
			const output = own(usage, "output");
			const cacheRead = own(usage, "cacheRead");
			const cacheWrite = own(usage, "cacheWrite");
			const totalTokens = own(usage, "totalTokens");
			const cost = own(usage, "cost");
			const costTotal = isRecord(cost) ? own(cost, "total") : undefined;
			if (
				!isNumber(input) ||
				!isNumber(output) ||
				!isNumber(cacheRead) ||
				!isNumber(cacheWrite) ||
				!isNumber(totalTokens) ||
				!isNumber(costTotal)
			) {
				throw new WireDecodeError("malformed", `${path}: usage fields invalid`);
			}
			message.usage = {
				input,
				output,
				cacheRead,
				cacheWrite,
				totalTokens,
				cost: { total: costTotal },
			};
		}
		return message;
	}

	if (role === "toolResult") {
		const toolCallId = own(value, "toolCallId");
		const toolName = own(value, "toolName");
		if (!isString(toolCallId) || !isString(toolName)) {
			throw new WireDecodeError("malformed", `${path}: toolResult requires toolCallId and toolName`);
		}
		const content = own(value, "content");
		if (!Array.isArray(content)) {
			throw new WireDecodeError("malformed", `${path}: toolResult content must be array`);
		}
		const isError = own(value, "isError");
		if (!isBoolean(isError)) {
			throw new WireDecodeError("malformed", `${path}: isError must be boolean`);
		}
		const message: WireMessage = {
			role: "toolResult",
			toolCallId,
			toolName,
			content: content.map((item, i) => parseTextOrImageContent(item, `${path}.content[${i}]`)),
			isError,
			timestamp,
		};
		const details = own(value, "details");
		if (details !== undefined) message.details = sanitizeUnknown(details);
		const id = own(value, "id");
		if (id !== undefined) {
			if (!isString(id)) throw new WireDecodeError("malformed", `${path}: id must be string`);
			message.id = id;
		}
		return message;
	}

	throw new WireDecodeError("malformed", `${path}: unknown message role ${role}`);
}

function parseAgentEvent(value: unknown, path: string): AgentEvent {
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: event requires type string`);
	}
	const type = own(value, "type");
	if (!isString(type)) {
		throw new WireDecodeError("malformed", `${path}: event requires type string`);
	}

	switch (type) {
		case "agent_start":
		case "agent_end":
		case "turn_start":
		case "turn_end":
			return { type };

		case "message_start":
		case "message_update":
		case "message_end":
			return {
				type,
				message: parseWireMessage(own(value, "message"), `${path}.message`),
			};

		case "tool_execution_start": {
			const toolCallId = own(value, "toolCallId");
			const toolName = own(value, "toolName");
			if (!isString(toolCallId) || !isString(toolName)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_start requires toolCallId, toolName`);
			}
			const ev: AgentEvent = {
				type: "tool_execution_start",
				toolCallId,
				toolName,
				args: sanitizeUnknown(own(value, "args")),
			};
			const intent = own(value, "intent");
			if (intent !== undefined) {
				if (!isString(intent)) {
					throw new WireDecodeError("malformed", `${path}: intent must be string`);
				}
				ev.intent = intent;
			}
			return ev;
		}

		case "tool_execution_update": {
			const toolCallId = own(value, "toolCallId");
			const toolName = own(value, "toolName");
			if (!isString(toolCallId) || !isString(toolName)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_update requires toolCallId, toolName`);
			}
			if (!Object.hasOwn(value, "partialResult")) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_update requires partialResult`);
			}
			return {
				type: "tool_execution_update",
				toolCallId,
				toolName,
				args: sanitizeUnknown(own(value, "args")),
				partialResult: sanitizeUnknown(own(value, "partialResult")),
			};
		}

		case "tool_execution_end": {
			const toolCallId = own(value, "toolCallId");
			const toolName = own(value, "toolName");
			if (!isString(toolCallId) || !isString(toolName)) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_end requires toolCallId, toolName`);
			}
			if (!Object.hasOwn(value, "result")) {
				throw new WireDecodeError("malformed", `${path}: tool_execution_end requires result`);
			}
			const ev: AgentEvent = {
				type: "tool_execution_end",
				toolCallId,
				toolName,
				result: sanitizeUnknown(own(value, "result")),
			};
			const isError = own(value, "isError");
			if (isError !== undefined) {
				if (!isBoolean(isError)) {
					throw new WireDecodeError("malformed", `${path}: isError must be boolean`);
				}
				ev.isError = isError;
			}
			return ev;
		}

		case "notice": {
			const level = own(value, "level");
			if (level !== "info" && level !== "warning" && level !== "error") {
				throw new WireDecodeError("malformed", `${path}: notice level invalid`);
			}
			const message = own(value, "message");
			if (!isString(message)) {
				throw new WireDecodeError("malformed", `${path}: notice requires message string`);
			}
			const ev: AgentEvent = { type: "notice", level, message };
			const source = own(value, "source");
			if (source !== undefined) {
				if (!isString(source)) {
					throw new WireDecodeError("malformed", `${path}: source must be string`);
				}
				ev.source = source;
			}
			return ev;
		}

		default:
			// omp: unknown event variants are skipped by consumers. At the wire
			// boundary we reject so callers never treat garbage as a known event.
			throw new WireDecodeError("unknown_frame", `${path}: unknown agent event type ${type}`, type);
	}
}

/** The part `ModelOption` and `ReasoningLevel` share. */
function parseChoice(value: unknown, path: string): ReasoningLevel {
	const id = isRecord(value) ? own(value, "id") : undefined;
	const name = isRecord(value) ? own(value, "name") : undefined;
	const description = isRecord(value) ? own(value, "description") : undefined;
	if (!isString(id) || !isString(name) || (description !== undefined && !isString(description))) {
		throw new WireDecodeError("malformed", `${path} requires id, name and an optional description`);
	}
	return { id, name, ...(description !== undefined ? { description } : {}) };
}

function parseSessionState(value: unknown, path: string): SessionState {
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: state must be object`);
	}
	const isStreaming = own(value, "isStreaming");
	const queuedMessageCount = own(value, "queuedMessageCount");
	if (!isBoolean(isStreaming) || !isInteger(queuedMessageCount) || queuedMessageCount < 0) {
		throw new WireDecodeError("malformed", `${path}: requires isStreaming and non-negative integer queuedMessageCount`);
	}
	const state: SessionState = {
		isStreaming,
		queuedMessageCount,
	};
	const sessionName = own(value, "sessionName");
	if (sessionName !== undefined) {
		if (!isString(sessionName)) throw new WireDecodeError("malformed", `${path}: sessionName must be string`);
		state.sessionName = sessionName;
	}
	const sessionId = own(value, "sessionId");
	if (sessionId !== undefined) {
		if (!isString(sessionId)) throw new WireDecodeError("malformed", `${path}: sessionId must be string`);
		state.sessionId = sessionId;
	}
	const cwd = own(value, "cwd");
	if (cwd !== undefined) {
		if (!isString(cwd)) throw new WireDecodeError("malformed", `${path}: cwd must be string`);
		state.cwd = cwd;
	}
	const thinkingLevel = own(value, "thinkingLevel");
	if (thinkingLevel !== undefined) {
		if (!isString(thinkingLevel)) {
			throw new WireDecodeError("malformed", `${path}: thinkingLevel must be string`);
		}
		state.thinkingLevel = thinkingLevel;
	}
	const isAborting = own(value, "isAborting");
	if (isAborting !== undefined) {
		if (!isBoolean(isAborting)) throw new WireDecodeError("malformed", `${path}: isAborting must be boolean`);
		state.isAborting = isAborting;
	}
	const model = own(value, "model");
	if (model !== undefined) {
		if (!isRecord(model)) throw new WireDecodeError("malformed", `${path}: model must be object`);
		const id = own(model, "id");
		const name = own(model, "name");
		const provider = own(model, "provider");
		const contextWindow = own(model, "contextWindow");
		if (!isString(id) || !isString(name) || !isString(provider)) {
			throw new WireDecodeError("malformed", `${path}: model requires id, name, provider`);
		}
		if (!isNumberOrNull(contextWindow)) {
			throw new WireDecodeError("malformed", `${path}: model.contextWindow must be number or null`);
		}
		state.model = {
			id,
			name,
			provider,
			contextWindow,
		};
	}
	const models = own(value, "models");
	if (models !== undefined) {
		if (!Array.isArray(models)) throw new WireDecodeError("malformed", `${path}: models must be array`);
		state.models = models.map((model, index) => {
			const at = `${path}: models[${index}]`;
			const levels = isRecord(model) ? own(model, "levels") : undefined;
			if (!Array.isArray(levels)) throw new WireDecodeError("malformed", `${at} requires levels`);
			return { ...parseChoice(model, at), levels: levels.map(level => parseChoice(level, `${at}.levels`)) };
		});
	}
	const signIn = own(value, "signIn");
	if (signIn !== undefined) {
		if (!isRecord(signIn)) throw new WireDecodeError("malformed", `${path}: signIn must be object`);
		const account = own(signIn, "account");
		const status = own(signIn, "status");
		const error = own(signIn, "error");
		if (!isString(account) || (status !== "required" && status !== "pending") || (error !== undefined && !isString(error))) {
			throw new WireDecodeError("malformed", `${path}: signIn fields are invalid`);
		}
		state.signIn = { account, status, ...(error !== undefined ? { error } : {}) };
	}
	const contextUsage = own(value, "contextUsage");
	if (contextUsage !== undefined) {
		if (!isRecord(contextUsage)) {
			throw new WireDecodeError("malformed", `${path}: contextUsage must be object`);
		}
		const tokens = own(contextUsage, "tokens");
		const contextWindow = own(contextUsage, "contextWindow");
		const percent = own(contextUsage, "percent");
		if (!isNumberOrNull(tokens) || !isNumberOrNull(contextWindow) || !isNumberOrNull(percent)) {
			throw new WireDecodeError("malformed", `${path}: contextUsage fields must be number or null`);
		}
		state.contextUsage = {
			tokens,
			contextWindow,
			percent,
		};
	}
	return state;
}

function parseActiveTool(value: unknown, path: string): ActiveToolCall {
	if (!isRecord(value)) {
		throw new WireDecodeError("malformed", `${path}: requires toolCallId, toolName`);
	}
	const toolCallId = own(value, "toolCallId");
	const toolName = own(value, "toolName");
	if (!isString(toolCallId) || !isString(toolName)) {
		throw new WireDecodeError("malformed", `${path}: requires toolCallId, toolName`);
	}
	const tool: ActiveToolCall = {
		toolCallId,
		toolName,
		args: sanitizeUnknown(own(value, "args")),
	};
	const intent = own(value, "intent");
	if (intent !== undefined) {
		if (!isString(intent)) throw new WireDecodeError("malformed", `${path}: intent must be string`);
		tool.intent = intent;
	}
	return tool;
}

function parseQuestionOptions(value: unknown, path: string): QuestionOption[] {
	if (!Array.isArray(value)) throw new WireDecodeError("malformed", `${path} must be an array`);
	return value.map((item, i) => {
		if (!isRecord(item)) {
			throw new WireDecodeError("malformed", `${path}[${i}] requires label string`);
		}
		const label = own(item, "label");
		if (!isString(label)) {
			throw new WireDecodeError("malformed", `${path}[${i}] requires label string`);
		}
		const option: QuestionOption = { label };
		const description = own(item, "description");
		if (description !== undefined) {
			if (!isString(description)) {
				throw new WireDecodeError("malformed", `${path}[${i}].description must be string`);
			}
			option.description = description;
		}
		return option;
	});
}

function parseConfirmIssues(value: unknown, path: string): ConfirmIssue[] {
	if (!Array.isArray(value)) throw new WireDecodeError("malformed", `${path} must be an array`);
	return value.map((item, i) => {
		if (!isRecord(item)) {
			throw new WireDecodeError("malformed", `${path}[${i}] requires id and message strings`);
		}
		const id = own(item, "id");
		const message = own(item, "message");
		if (!isString(id) || !isString(message)) {
			throw new WireDecodeError("malformed", `${path}[${i}] requires id and message strings`);
		}
		return { id, message };
	});
}

function parseHostFrame(raw: Record<string, unknown>): HostFrame {
	const t = own(raw, "t");
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "host frame missing t");
	}

	switch (t) {
		case "welcome": {
			const proto = requireProto(own(raw, "proto"), "welcome");
			const frame: HostFrame = { t: "welcome", proto };
			const state = own(raw, "state");
			if (state !== undefined) frame.state = parseSessionState(state, "welcome.state");
			const sessionId = own(raw, "sessionId");
			if (sessionId !== undefined) {
				if (!isString(sessionId)) {
					throw new WireDecodeError("malformed", "welcome.sessionId must be string");
				}
				frame.sessionId = sessionId;
			}
			return frame;
		}
		case "event":
			return { t: "event", event: parseAgentEvent(own(raw, "event"), "event.event") };
		case "state":
			return { t: "state", state: parseSessionState(own(raw, "state"), "state.state") };
		case "approval-request": {
			const id = own(raw, "id");
			const toolCallId = own(raw, "toolCallId");
			const toolName = own(raw, "toolName");
			if (!isString(id) || !isString(toolCallId) || !isString(toolName)) {
				throw new WireDecodeError(
					"malformed",
					"approval-request requires id, toolCallId, toolName strings",
				);
			}
			if (!Object.hasOwn(raw, "args")) {
				throw new WireDecodeError("malformed", "approval-request requires args");
			}
			const frame: HostFrame = {
				t: "approval-request",
				id,
				toolCallId,
				toolName,
				args: sanitizeUnknown(own(raw, "args")),
			};
			const level = own(raw, "level");
			if (level !== undefined) {
				if (!isString(level)) throw new WireDecodeError("malformed", "approval-request.level must be string");
				frame.level = level;
			}
			const intent = own(raw, "intent");
			if (intent !== undefined) {
				if (!isString(intent)) throw new WireDecodeError("malformed", "approval-request.intent must be string");
				frame.intent = intent;
			}
			return frame;
		}
		case "outcome": {
			const outcome = own(raw, "outcome");
			if (!isString(outcome)) {
				throw new WireDecodeError("malformed", "outcome requires outcome string");
			}
			const frame: HostFrame = { t: "outcome", outcome };
			const id = own(raw, "id");
			if (id !== undefined) {
				if (!isString(id)) throw new WireDecodeError("malformed", "outcome.id must be string");
				frame.id = id;
			}
			const toolCallId = own(raw, "toolCallId");
			if (toolCallId !== undefined) {
				if (!isString(toolCallId)) {
					throw new WireDecodeError("malformed", "outcome.toolCallId must be string");
				}
				frame.toolCallId = toolCallId;
			}
			const toolName = own(raw, "toolName");
			if (toolName !== undefined) {
				if (!isString(toolName)) throw new WireDecodeError("malformed", "outcome.toolName must be string");
				frame.toolName = toolName;
			}
			const data = own(raw, "data");
			if (data !== undefined) frame.data = sanitizeUnknown(data);
			const units = own(raw, "units");
			if (units !== undefined) frame.units = sanitizeUnknown(units);
			const hint = own(raw, "hint");
			if (hint !== undefined) {
				if (!isString(hint)) throw new WireDecodeError("malformed", "outcome.hint must be string");
				frame.hint = hint;
			}
			return frame;
		}
		case "approval-end": {
			const id = own(raw, "id");
			const approved = own(raw, "approved");
			if (!isString(id) || !isBoolean(approved)) {
				throw new WireDecodeError("malformed", "approval-end requires id string and approved boolean");
			}
			const frame: HostFrame = { t: "approval-end", id, approved };
			const reason = own(raw, "reason");
			if (reason !== undefined) {
				if (!isString(reason)) throw new WireDecodeError("malformed", "approval-end.reason must be string");
				frame.reason = reason;
			}
			return frame;
		}
		case "question-request": {
			const id = own(raw, "id");
			const question = own(raw, "question");
			if (!isString(id) || !isString(question)) {
				throw new WireDecodeError("malformed", "question-request requires id and question strings");
			}
			const frame: HostFrame = {
				t: "question-request",
				id,
				question,
				options: parseQuestionOptions(own(raw, "options"), "question-request.options"),
			};
			const recommended = own(raw, "recommended");
			if (recommended !== undefined) {
				if (!isInteger(recommended) || recommended < 0) {
					throw new WireDecodeError(
						"malformed",
						"question-request.recommended must be a non-negative integer",
					);
				}
				frame.recommended = recommended;
			}
			const confirmIssues = own(raw, "confirmIssues");
			if (confirmIssues !== undefined) {
				frame.confirmIssues = parseConfirmIssues(confirmIssues, "question-request.confirmIssues");
			}
			return frame;
		}
		case "question-end": {
			const id = own(raw, "id");
			if (!isString(id)) throw new WireDecodeError("malformed", "question-end requires id string");
			return { t: "question-end", id };
		}
		case "snapshot": {
			const sessionId = own(raw, "sessionId");
			const isStreaming = own(raw, "isStreaming");
			if (!isString(sessionId) || !isBoolean(isStreaming)) {
				throw new WireDecodeError("malformed", "snapshot requires sessionId string and isStreaming boolean");
			}
			const messages = own(raw, "messages");
			const activeTools = own(raw, "activeTools");
			if (!Array.isArray(messages) || !Array.isArray(activeTools)) {
				throw new WireDecodeError("malformed", "snapshot requires messages and activeTools arrays");
			}
			const frame: HostFrame = {
				t: "snapshot",
				sessionId,
				isStreaming,
				messages: messages.map((m, i) => parseWireMessage(m, `snapshot.messages[${i}]`)),
				activeTools: activeTools.map((tool, i) => parseActiveTool(tool, `snapshot.activeTools[${i}]`)),
			};
			const stream = own(raw, "stream");
			if (stream !== undefined) frame.stream = parseWireMessage(stream, "snapshot.stream");
			return frame;
		}
		case "error": {
			const message = own(raw, "message");
			if (!isString(message)) {
				throw new WireDecodeError("malformed", "error requires message string");
			}
			const frame: HostFrame = { t: "error", message };
			const code = own(raw, "code");
			if (code !== undefined) {
				if (!isString(code)) throw new WireDecodeError("malformed", "error.code must be string");
				frame.code = code;
			}
			return frame;
		}
		case "bye": {
			const frame: HostFrame = { t: "bye" };
			const reason = own(raw, "reason");
			if (reason !== undefined) {
				if (!isString(reason)) throw new WireDecodeError("malformed", "bye.reason must be string");
				frame.reason = reason;
			}
			return frame;
		}
		default:
			throw new WireDecodeError("unknown_frame", `unknown host frame t=${t}`, t);
	}
}

function parseClientFrame(raw: Record<string, unknown>): ClientFrame {
	const t = own(raw, "t");
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "client frame missing t");
	}

	switch (t) {
		case "hello": {
			const proto = requireProto(own(raw, "proto"), "hello");
			const frame: ClientFrame = { t: "hello", proto };
			const name = own(raw, "name");
			if (name !== undefined) {
				if (!isString(name)) throw new WireDecodeError("malformed", "hello.name must be string");
				frame.name = name;
			}
			const ticket = own(raw, "ticket");
			if (ticket !== undefined) {
				if (!isString(ticket)) throw new WireDecodeError("malformed", "hello.ticket must be string");
				frame.ticket = ticket;
			}
			return frame;
		}
		case "prompt": {
			const text = own(raw, "text");
			if (!isString(text)) throw new WireDecodeError("malformed", "prompt requires text string");
			const frame: ClientFrame = { t: "prompt", text };
			const images = parseImages(own(raw, "images"), "prompt.images");
			if (images) frame.images = images;
			return frame;
		}
		case "approve": {
			const id = own(raw, "id");
			if (!isString(id)) throw new WireDecodeError("malformed", "approve requires id string");
			return { t: "approve", id };
		}
		case "deny": {
			const id = own(raw, "id");
			if (!isString(id)) throw new WireDecodeError("malformed", "deny requires id string");
			const frame: ClientFrame = { t: "deny", id };
			const reason = own(raw, "reason");
			if (reason !== undefined) {
				if (!isString(reason)) throw new WireDecodeError("malformed", "deny.reason must be string");
				frame.reason = reason;
			}
			return frame;
		}
		case "answer": {
			const id = own(raw, "id");
			if (!isString(id)) throw new WireDecodeError("malformed", "answer requires id string");
			const selected = own(raw, "selected");
			const custom = own(raw, "custom");
			if (selected !== undefined && !isString(selected)) {
				throw new WireDecodeError("malformed", "answer.selected must be string");
			}
			if (custom !== undefined && !isString(custom)) {
				throw new WireDecodeError("malformed", "answer.custom must be string");
			}
			if ((selected === undefined) === (custom === undefined)) {
				throw new WireDecodeError("malformed", "answer requires exactly one of selected or custom");
			}
			const frame: ClientFrame = { t: "answer", id };
			if (selected !== undefined) frame.selected = selected;
			if (custom !== undefined) frame.custom = custom;
			return frame;
		}
		case "abort":
			return { t: "abort" };
		case "steer": {
			const text = own(raw, "text");
			if (!isString(text)) throw new WireDecodeError("malformed", "steer requires text string");
			const frame: ClientFrame = { t: "steer", text };
			const images = parseImages(own(raw, "images"), "steer.images");
			if (images) frame.images = images;
			return frame;
		}
		case "followUp": {
			const text = own(raw, "text");
			if (!isString(text)) throw new WireDecodeError("malformed", "followUp requires text string");
			const frame: ClientFrame = { t: "followUp", text };
			const images = parseImages(own(raw, "images"), "followUp.images");
			if (images) frame.images = images;
			return frame;
		}
		case "new_session":
			return { t: "new_session" };
		case "sign_in":
			return { t: "sign_in" };
		case "set_model": {
			const id = own(raw, "id");
			const level = own(raw, "level");
			if (!isString(id)) throw new WireDecodeError("malformed", "set_model requires id string");
			if (level !== undefined && !isString(level)) throw new WireDecodeError("malformed", "set_model.level must be string");
			return { t: "set_model", id, ...(level !== undefined ? { level } : {}) };
		}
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

const CLIENT_TAGS = new Set(["hello", "prompt", "approve", "deny", "answer", "abort", "steer", "followUp", "new_session", "sign_in", "set_model"]);

/**
 * Encode a frame to a JSON string (no trailing newline).
 * Rejects non-object frames and non-finite numbers (`NaN`, `Infinity`, `-Infinity`)
 * so encoded output never silently turns numeric fields into `null`.
 * @throws WireDecodeError | Error when the value is not safely JSON-serializable.
 */
export function encodeFrame(frame: WireFrame): string {
	if (!isRecord(frame)) {
		throw new WireDecodeError("malformed", "frame must be a JSON object");
	}
	const json = JSON.stringify(frame, (key, value: unknown) => {
		if (typeof value === "number" && !Number.isFinite(value)) {
			throw new WireDecodeError(
				"malformed",
				`cannot encode non-finite number${key ? ` at "${key}"` : ""}: ${String(value)}`,
			);
		}
		return value;
	});
	if (typeof json !== "string") {
		throw new WireDecodeError("malformed", "frame cannot be encoded to JSON");
	}
	return json;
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
	const t = own(value, "t");
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "host frame missing t");
	}
	if (!HOST_TAGS.has(t)) {
		throw new WireDecodeError("unknown_frame", `unknown host frame t=${t}`, t);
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
	const t = own(value, "t");
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "client frame missing t");
	}
	if (!CLIENT_TAGS.has(t)) {
		throw new WireDecodeError("unknown_frame", `unknown client frame t=${t}`, t);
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
	const t = own(value, "t");
	if (!isString(t)) {
		throw new WireDecodeError("missing_tag", "frame missing t");
	}
	if (HOST_TAGS.has(t)) return parseHostFrame(value);
	if (CLIENT_TAGS.has(t)) return parseClientFrame(value);
	throw new WireDecodeError("unknown_frame", `unknown frame t=${t}`, t);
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
