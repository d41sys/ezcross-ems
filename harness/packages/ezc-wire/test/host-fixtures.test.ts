import { describe, expect, it } from "bun:test";
import { readFileSync, writeFileSync } from "node:fs";
import {
	type AssistantMessage,
	type ClientFrame,
	decodeClientFrame,
	decodeHostFrame,
	encodeFrame,
	type HostFrame,
	type WireMessage,
	WIRE_PROTO,
} from "../src/index.ts";

/**
 * Canonical host → client turn, encoded by the real encoder. The browser drawer
 * (`frontend/test/lib/agent/ezc-wire-source.test.ts`) replays the same file
 * through its mirrored decoder, so a change to the wire shape fails here first
 * and then in the frontend until both sides agree.
 *
 * Regenerate after an intentional wire change: `UPDATE_WIRE_FIXTURES=1 bun test host-fixtures`.
 */
const FIXTURE = new URL("./fixtures/host-frames.ndjson", import.meta.url);

const usage = { input: 12, output: 7, cacheRead: 0, cacheWrite: 0, totalTokens: 19, cost: { total: 0.0004 } };

const CANONICAL_TURN: HostFrame[] = [
	{
		t: "welcome",
		proto: WIRE_PROTO,
		sessionId: "user-7",
		state: { isStreaming: false, queuedMessageCount: 0, sessionId: "user-7", sessionName: "drawer" },
	},
	{ t: "event", event: { type: "agent_start" } },
	{ t: "event", event: { type: "turn_start" } },
	{ t: "event", event: { type: "message_start", message: { role: "user", content: "Forecast Innova", timestamp: 1_700_000_000_000, id: "user-7:0" } } },
	{ t: "event", event: { type: "message_end", message: { role: "user", content: "Forecast Innova", timestamp: 1_700_000_000_000, id: "user-7:0" } } },
	{
		t: "event",
		event: {
			type: "message_start",
			message: { role: "assistant", content: [], model: "scripted-1", stopReason: "stop", timestamp: 1_700_000_000_100, id: "user-7:1" },
		},
	},
	{
		t: "event",
		event: {
			type: "message_update",
			message: {
				role: "assistant",
				content: [
					{ type: "thinking", thinking: "plan the run" },
					{ type: "text", text: "Checking the dataset" },
				],
				model: "scripted-1",
				stopReason: "stop",
				timestamp: 1_700_000_000_100,
				id: "user-7:1",
			},
		},
	},
	{
		t: "event",
		event: {
			type: "message_end",
			message: {
				role: "assistant",
				content: [
					{ type: "text", text: "Checking the dataset" },
					{ type: "toolCall", id: "call-1", name: "dataset_inspect", arguments: { dataset_id: 3 }, intent: "Inspect dataset" },
				],
				model: "scripted-1",
				usage,
				stopReason: "toolUse",
				timestamp: 1_700_000_000_100,
				id: "user-7:1",
			},
		},
	},
	{ t: "approval-request", id: "call-1", toolCallId: "call-1", toolName: "dataset_inspect", args: { dataset_id: 3 }, level: "read" },
	{ t: "approval-end", id: "call-1", approved: true },
	{
		t: "question-request",
		id: "call-q1",
		question: "Accept these pre-flight issues?",
		options: [{ label: "Accept" }, { label: "Don't accept" }],
		confirmIssues: [{ id: "tft.rollout", message: "The 48 h horizon is longer than TFT's native 24 h." }],
	},
	{ t: "question-end", id: "call-q1" },
	{ t: "event", event: { type: "tool_execution_start", toolCallId: "call-1", toolName: "dataset_inspect", args: { dataset_id: 3 }, intent: "Inspect dataset" } },
	{ t: "event", event: { type: "tool_execution_update", toolCallId: "call-1", toolName: "dataset_inspect", args: { dataset_id: 3 }, partialResult: { progress: 0.5 } } },
	{
		t: "event",
		event: { type: "tool_execution_end", toolCallId: "call-1", toolName: "dataset_inspect", result: { outcome: "ok", data: { rows: 8760 } }, isError: false },
	},
	{
		t: "event",
		event: {
			type: "message_end",
			message: {
				role: "toolResult",
				toolCallId: "call-1",
				toolName: "dataset_inspect",
				content: [{ type: "text", text: "8760 rows" }],
				details: { outcome: "ok", data: { rows: 8760 } },
				isError: false,
				timestamp: 1_700_000_000_200,
				id: "user-7:2",
			},
		},
	},
	{ t: "event", event: { type: "notice", level: "info", message: "Approved dataset_inspect", source: "approval" } },
	{
		t: "event",
		event: {
			type: "message_end",
			message: {
				role: "assistant",
				content: [{ type: "text", text: "Stopped." }],
				model: "scripted-1",
				stopReason: "aborted",
				errorMessage: "Request was aborted",
				timestamp: 1_700_000_000_300,
				id: "user-7:3",
			},
		},
	},
	{ t: "event", event: { type: "turn_end" } },
	{ t: "event", event: { type: "agent_end" } },
	{ t: "state", state: { isStreaming: false, queuedMessageCount: 0, sessionId: "user-7" } },
	{ t: "outcome", outcome: "aborted", id: "user-7" },
	{ t: "error", message: "Protocol mismatch: client 1, server 2", code: "proto_mismatch" },
	{ t: "bye", reason: "proto_mismatch" },
];

const encoded = `${CANONICAL_TURN.map(frame => encodeFrame(frame)).join("\n")}\n`;

/**
 * What a tab receives after it (re)connects while a run is going: transcript first, then the
 * approval that is still open. Line order is part of the contract; the drawer test replays slices of it.
 */
const REPLAY_FIXTURE = new URL("./fixtures/host-replay.ndjson", import.meta.url);

const askMessage: WireMessage = { role: "user", content: "Forecast Innova", timestamp: 1_700_000_000_000, id: "user-7:0" };
const callMessage: WireMessage = {
	role: "assistant",
	content: [
		{ type: "thinking", thinking: "plan the run" },
		{ type: "text", text: "Checking the dataset" },
		{ type: "toolCall", id: "call-1", name: "dataset_inspect", arguments: { dataset_id: 3 } },
	],
	model: "scripted-1",
	usage,
	stopReason: "toolUse",
	timestamp: 1_700_000_000_100,
	id: "user-7:1",
};
const resultMessage: WireMessage = {
	role: "toolResult",
	toolCallId: "call-1",
	toolName: "dataset_inspect",
	content: [{ type: "text", text: "8760 rows" }],
	details: { outcome: "ok", data: { rows: 8760 } },
	isError: false,
	timestamp: 1_700_000_000_200,
	id: "user-7:2",
};
const partialReply: AssistantMessage = {
	role: "assistant",
	content: [{ type: "text", text: "8760 hourly rows, no gaps" }],
	model: "scripted-1",
	stopReason: "stop",
	timestamp: 1_700_000_000_300,
	id: "user-7:3",
};

const REPLAY_TURN: HostFrame[] = [
	{
		t: "welcome",
		proto: WIRE_PROTO,
		sessionId: "user-7",
		state: { isStreaming: true, queuedMessageCount: 0, sessionId: "user-7" },
	},
	// Reload while a tool waits for approval.
	{
		t: "snapshot",
		sessionId: "user-7",
		isStreaming: true,
		messages: [askMessage, callMessage],
		activeTools: [{ toolCallId: "call-1", toolName: "dataset_inspect", args: { dataset_id: 3 } }],
	},
	{ t: "approval-request", id: "call-1", toolCallId: "call-1", toolName: "dataset_inspect", args: { dataset_id: 3 }, level: "read" },
	// Reload while the final reply is streaming.
	{
		t: "snapshot",
		sessionId: "user-7",
		isStreaming: true,
		messages: [askMessage, callMessage, resultMessage],
		stream: partialReply,
		activeTools: [],
	},
	{ t: "event", event: { type: "message_end", message: { ...partialReply, content: [{ type: "text", text: "8760 hourly rows, no gaps." }] } } },
	// `new_session` answered with an empty snapshot of the new session.
	{ t: "snapshot", sessionId: "user-7-2e1f", isStreaming: false, messages: [], activeTools: [] },
];

const replayEncoded = `${REPLAY_TURN.map(frame => encodeFrame(frame)).join("\n")}\n`;

const HOST_FIXTURES: Array<[string, URL, HostFrame[], string]> = [
	["canonical turn", FIXTURE, CANONICAL_TURN, encoded],
	["reconnect replay", REPLAY_FIXTURE, REPLAY_TURN, replayEncoded],
];

describe.each(HOST_FIXTURES)("host frame fixture: %s", (_name, file, frames, text) => {
	it("matches what the encoder emits today", () => {
		if (process.env.UPDATE_WIRE_FIXTURES === "1") writeFileSync(file, text);
		expect(readFileSync(file, "utf8")).toBe(text);
	});

	it("decodes back to the same frames", () => {
		const lines = readFileSync(file, "utf8").trimEnd().split("\n");
		expect(lines.map(line => decodeHostFrame(line))).toEqual(frames);
	});
});

/**
 * Client → host frames the drawer sends after `hello`
 * (`frontend/lib/agent/ezc-wire-source.ts`). The frontend test asserts its
 * outgoing JSON equals these lines; the host decoder must accept them.
 */
const CLIENT_FIXTURE = new URL("./fixtures/client-frames.ndjson", import.meta.url);

const CLIENT_FRAMES: ClientFrame[] = [
	{ t: "prompt", text: "Forecast Innova" },
	{ t: "steer", text: "Use the weekday profile" },
	{ t: "followUp", text: "Then compare with the baseline" },
	{ t: "approve", id: "call-1" },
	{ t: "deny", id: "call-2", reason: "Not on the production dataset" },
	{ t: "answer", id: "call-q1", selected: "Accept" },
	{ t: "answer", id: "call-q2", custom: "Use the model from last week" },
	{ t: "abort" },
	{ t: "new_session" },
	{ t: "sign_in" },
	{ t: "set_model", id: "gpt-6-sol" },
	{ t: "set_model", id: "gpt-6-sol", level: "high" },
];

const clientEncoded = `${CLIENT_FRAMES.map(frame => encodeFrame(frame)).join("\n")}\n`;

describe("client frame fixture", () => {
	it("matches what the encoder emits today", () => {
		if (process.env.UPDATE_WIRE_FIXTURES === "1") writeFileSync(CLIENT_FIXTURE, clientEncoded);
		expect(readFileSync(CLIENT_FIXTURE, "utf8")).toBe(clientEncoded);
	});

	it("is accepted by the host decoder", () => {
		const lines = readFileSync(CLIENT_FIXTURE, "utf8").trimEnd().split("\n");
		expect(lines.map(line => decodeClientFrame(line))).toEqual(CLIENT_FRAMES);
	});
});
