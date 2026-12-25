import { describe, expect, it } from "bun:test";
import {
	WIRE_PROTO,
	WireDecodeError,
	decodeClientFrame,
	decodeFrame,
	decodeHostFrame,
	encodeFrame,
	tryDecodeFrame,
	tryDecodeHostFrame,
	type AgentEvent,
	type ClientFrame,
	type HostFrame,
	type WireMessage,
} from "../src/index.ts";

const userMessage: WireMessage = {
	role: "user",
	content: "hello",
	timestamp: 1_700_000_000_000,
};

const assistantMessage: WireMessage = {
	role: "assistant",
	content: [{ type: "text", text: "hi" }],
	model: "test/model",
	stopReason: "stop",
	timestamp: 1_700_000_000_100,
};

const toolResultMessage: WireMessage = {
	role: "toolResult",
	toolCallId: "call_1",
	toolName: "read",
	content: [{ type: "text", text: "ok" }],
	isError: false,
	timestamp: 1_700_000_000_200,
};

const hostFixtures: HostFrame[] = [
	{ t: "welcome", proto: WIRE_PROTO, sessionId: "s1" },
	{
		t: "welcome",
		proto: WIRE_PROTO,
		state: { isStreaming: false, queuedMessageCount: 0, cwd: "/tmp" },
	},
	{ t: "event", event: { type: "agent_start" } },
	{ t: "event", event: { type: "agent_end" } },
	{ t: "event", event: { type: "turn_start" } },
	{ t: "event", event: { type: "turn_end" } },
	{ t: "event", event: { type: "message_start", message: userMessage } },
	{ t: "event", event: { type: "message_update", message: assistantMessage } },
	{ t: "event", event: { type: "message_end", message: assistantMessage } },
	{ t: "event", event: { type: "message_end", message: toolResultMessage } },
	{
		t: "event",
		event: {
			type: "tool_execution_start",
			toolCallId: "call_1",
			toolName: "run_forecast",
			args: { site: "innova" },
			intent: "forecast day-ahead",
		},
	},
	{
		t: "event",
		event: {
			type: "tool_execution_update",
			toolCallId: "call_1",
			toolName: "run_forecast",
			args: { site: "innova" },
			partialResult: { progress: 0.5 },
		},
	},
	{
		t: "event",
		event: {
			type: "tool_execution_end",
			toolCallId: "call_1",
			toolName: "run_forecast",
			result: { outcome: "ok", data: { mape: 0.12 } },
			isError: false,
		},
	},
	{
		t: "event",
		event: { type: "notice", level: "warning", message: "slow model", source: "budget" },
	},
	{
		t: "state",
		state: {
			isStreaming: true,
			queuedMessageCount: 2,
			sessionName: "forecast",
			model: { id: "m", name: "M", provider: "p", contextWindow: 128000 },
			contextUsage: { tokens: 100, contextWindow: 128000, percent: 1 },
			isAborting: false,
		},
	},
	{
		t: "approval-request",
		id: "appr_1",
		toolCallId: "call_2",
		toolName: "schedule_forecast",
		args: { when: "tomorrow" },
		level: "write_task",
		intent: "schedule",
	},
	{ t: "approval-end", id: "appr_1", approved: true },
	{ t: "approval-end", id: "appr_2", approved: false, reason: "run aborted" },
	{
		t: "question-request",
		id: "call_3",
		question: "Which model should the pipeline use?",
		options: [{ label: "TiDE", description: "native 96 h" }, { label: "auto" }],
		recommended: 0,
	},
	{
		t: "question-request",
		id: "call_4",
		question: "Accept these pre-flight issues?",
		options: [{ label: "Accept" }, { label: "Don't accept" }],
		confirmIssues: [{ id: "tft.rollout", message: "The 48 h horizon is longer than TFT's native 24 h." }],
	},
	{ t: "question-end", id: "call_3" },
	{
		t: "snapshot",
		sessionId: "u1-abc",
		isStreaming: true,
		messages: [userMessage, assistantMessage, toolResultMessage],
		stream: { ...assistantMessage, id: "u1-abc:3" },
		activeTools: [{ toolCallId: "call_2", toolName: "schedule_forecast", args: { when: "tomorrow" }, intent: "schedule" }],
	},
	{ t: "snapshot", sessionId: "u1-def", isStreaming: false, messages: [], activeTools: [] },
	{
		t: "outcome",
		id: "appr_1",
		toolCallId: "call_2",
		toolName: "schedule_forecast",
		outcome: "ok",
		data: { runId: 9 },
		units: { mape: "%" },
		hint: "within baseline",
	},
	{ t: "outcome", outcome: "aborted" },
	{ t: "error", message: "provider down", code: "provider_error" },
	{ t: "error", message: "boom" },
	{ t: "bye", reason: "logout" },
	{ t: "bye" },
];

const clientFixtures: ClientFrame[] = [
	{ t: "hello", proto: WIRE_PROTO, name: "drawer" },
	{ t: "hello", proto: WIRE_PROTO },
	{ t: "hello", proto: WIRE_PROTO, ticket: "tkt_abc", name: "drawer" },
	{ t: "prompt", text: "forecast innova" },
	{
		t: "prompt",
		text: "with image",
		images: [{ type: "image", data: "aaa", mimeType: "image/png" }],
	},
	{ t: "approve", id: "appr_1" },
	{ t: "deny", id: "appr_1", reason: "too risky" },
	{ t: "deny", id: "appr_2" },
	{ t: "answer", id: "call_3", selected: "TiDE" },
	{ t: "answer", id: "call_3", custom: "the one used last week" },
	{ t: "abort" },
	{ t: "new_session" },
	{ t: "sign_in" },
	{ t: "set_model", id: "gpt-6", level: "high" },
	{ t: "set_model", id: "gpt-6" },
	{ t: "steer", text: "use TiDE" },
	{ t: "followUp", text: "also export csv" },
	{
		t: "steer",
		text: "see chart",
		images: [{ type: "image", data: "bbb", mimeType: "image/jpeg" }],
	},
	{
		t: "followUp",
		text: "annotate",
		images: [{ type: "image", data: "ccc", mimeType: "image/webp" }],
	},
];

describe("encodeFrame / decodeFrame round-trip", () => {
	it("round-trips every host frame fixture", () => {
		for (const frame of hostFixtures) {
			const json = encodeFrame(frame);
			const decoded = decodeHostFrame(json);
			expect(decoded).toEqual(frame);
			expect(decodeFrame(json)).toEqual(frame);
		}
	});

	it("round-trips every client frame fixture", () => {
		for (const frame of clientFixtures) {
			const json = encodeFrame(frame);
			const decoded = decodeClientFrame(json);
			expect(decoded).toEqual(frame);
			expect(decodeFrame(json)).toEqual(frame);
		}
	});
});

describe("reject malformed and unknown frames", () => {
	it("rejects non-objects", () => {
		expect(() => decodeFrame(null)).toThrow(WireDecodeError);
		expect(() => decodeFrame([])).toThrow(WireDecodeError);
		expect(() => decodeFrame("not-json")).toThrow(WireDecodeError);
		const r = tryDecodeFrame(42);
		expect(r.ok).toBe(false);
		if (!r.ok) expect(r.error.code).toBe("not_object");
	});

	it("rejects unknown frame tags", () => {
		const r = tryDecodeFrame({ t: "teleport" });
		expect(r.ok).toBe(false);
		if (!r.ok) {
			expect(r.error.code).toBe("unknown_frame");
			expect(r.error.detail).toBe("teleport");
		}
	});

	it("rejects unknown agent event types", () => {
		const r = tryDecodeHostFrame({ t: "event", event: { type: "mind_meld" } });
		expect(r.ok).toBe(false);
		if (!r.ok) expect(r.error.code).toBe("unknown_frame");
	});

	it("rejects malformed approval-request", () => {
		expect(() => decodeHostFrame({ t: "approval-request", id: 1 })).toThrow(WireDecodeError);
		expect(() =>
			decodeHostFrame({ t: "approval-request", id: "a", toolCallId: "b", toolName: "c" }),
		).toThrow(WireDecodeError);
	});

	it("rejects malformed question-request and question-end", () => {
		const base = { t: "question-request", id: "q", question: "?", options: [{ label: "a" }] };
		expect(() => decodeHostFrame({ ...base, question: 1 })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, options: "a" })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, options: [{ description: "no label" }] })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, recommended: "0" })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, confirmIssues: [{ id: "x" }] })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ t: "question-end" })).toThrow(WireDecodeError);
	});

	it("rejects an answer that is not exactly one of selected or custom", () => {
		expect(() => decodeClientFrame({ t: "answer", id: "q" })).toThrow(WireDecodeError);
		expect(() => decodeClientFrame({ t: "answer", id: "q", selected: "a", custom: "b" })).toThrow(WireDecodeError);
		expect(() => decodeClientFrame({ t: "answer", id: "q", selected: 3 })).toThrow(WireDecodeError);
		expect(() => decodeClientFrame({ t: "answer", selected: "a" })).toThrow(WireDecodeError);
	});

	it("rejects malformed prompt", () => {
		expect(() => decodeClientFrame({ t: "prompt", text: 3 })).toThrow(WireDecodeError);
	});

	it("rejects malformed snapshot and approval-end", () => {
		const base = { t: "snapshot", sessionId: "s1", isStreaming: false, messages: [], activeTools: [] };
		expect(() => decodeHostFrame({ ...base, messages: "none" })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, isStreaming: "no" })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, messages: [{ role: "user", content: "x" }] })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ ...base, activeTools: [{ toolName: "t" }] })).toThrow(WireDecodeError);
		expect(() => decodeHostFrame({ t: "approval-end", id: "a" })).toThrow(WireDecodeError);
	});

	it("rejects malformed message payloads", () => {
		expect(() =>
			decodeHostFrame({
				t: "event",
				event: { type: "message_start", message: { role: "user", content: "x" } },
			}),
		).toThrow(WireDecodeError);
	});

	it("rejects client frame on host decoder and vice versa", () => {
		expect(() => decodeHostFrame({ t: "prompt", text: "x" })).toThrow(WireDecodeError);
		expect(() => decodeClientFrame({ t: "error", message: "x" })).toThrow(WireDecodeError);
	});
});

describe("protocol version mismatch", () => {
	it("rejects hello with wrong proto", () => {
		const r = tryDecodeFrame({ t: "hello", proto: WIRE_PROTO + 1 });
		expect(r.ok).toBe(false);
		if (!r.ok) {
			expect(r.error.code).toBe("proto_mismatch");
			expect(r.error.message).toContain(String(WIRE_PROTO));
		}
	});
});

describe("agent event coverage", () => {
	it("covers every AgentEvent discriminant used by the UI", () => {
		const types: AgentEvent["type"][] = [
			"agent_start",
			"agent_end",
			"turn_start",
			"turn_end",
			"message_start",
			"message_update",
			"message_end",
			"tool_execution_start",
			"tool_execution_update",
			"tool_execution_end",
			"notice",
		];
		for (const type of types) {
			const found = hostFixtures.some((f) => f.t === "event" && f.event.type === type);
			expect(found).toBe(true);
		}
	});
});
