import { describe, expect, it } from "bun:test";
import type { AgentSessionEvent } from "@ezcross/ezc-harness";
import { decodeHostFrame, encodeFrame, type HostFrame } from "@ezcross/ezc-wire";
import {
	dispatchHostFrames,
	forwardSessionEvent,
	type SessionEventError,
	sessionEventToHostFrames,
	stamp,
} from "../src/session-events.ts";

const idFor = (phase: "open" | "settled") => `s-1:${phase === "open" ? 1 : 0}`;

describe("stamp hardening", () => {
	it("rejects non-object messages and invalid ids", () => {
		expect(() => stamp(null, "s:0")).toThrow(TypeError);
		expect(() => stamp("hello", "s:0")).toThrow(TypeError);
		expect(() => stamp([], "s:0")).toThrow(TypeError);
		expect(() => stamp({ role: "user", content: "hi", timestamp: 1 }, "")).toThrow(TypeError);
	});

	it("sanitizes non-finite timestamp/usage, cycles, BigInt, throwing getters, and prototype keys without mutating source", () => {
		const cyclicDetails: Record<string, unknown> = { ok: 1, big: 99n, badNum: Number.NaN };
		cyclicDetails.self = cyclicDetails;
		Object.defineProperty(cyclicDetails, "explode", {
			enumerable: true,
			get() {
				throw new Error("boom");
			},
		});

		const source = {
			role: "assistant",
			content: [{ type: "text", text: "ok" }],
			model: "m-1",
			stopReason: "stop",
			timestamp: Number.NaN,
			usage: {
				input: Number.POSITIVE_INFINITY,
				output: 12,
				cacheRead: Number.NaN,
				cacheWrite: 0,
				totalTokens: Number.NEGATIVE_INFINITY,
				cost: { total: Number.NaN },
			},
			details: cyclicDetails,
			...JSON.parse('{"__proto__":{"polluted":true},"constructor":{"bad":true}}'),
		};

		const stamped = stamp(source, "s-1:0", { maxStringChars: 50 });
		expect(stamped.id).toBe("s-1:0");
		expect(stamped.timestamp).toBe(0);
		expect(stamped.role).toBe("assistant");
		if (stamped.role === "assistant") {
			expect(stamped.usage).toEqual({
				input: 0,
				output: 12,
				cacheRead: 0,
				cacheWrite: 0,
				totalTokens: 0,
				cost: { total: 0 },
			});
		}
		expect(Object.hasOwn(stamped as unknown as Record<string, unknown>, "__proto__")).toBe(false);
		expect(Object.hasOwn(stamped as unknown as Record<string, unknown>, "constructor")).toBe(false);
		expect(({} as Record<string, unknown>).polluted).toBeUndefined();

		// Source object was not mutated.
		expect(Number.isNaN(source.timestamp)).toBe(true);
		expect("id" in source).toBe(false);

		// Encodes and strictly decodes cleanly on the wire.
		const wireFrame: HostFrame = { t: "event", event: { type: "message_end", message: stamped } };
		const decoded = decodeHostFrame(encodeFrame(wireFrame));
		expect(decoded.t).toBe("event");
	});
});

describe("sessionEventToHostFrames hardening", () => {
	it("returns [] and reports diagnostics for null, malformed, or unknown events", () => {
		const errors: SessionEventError[] = [];
		expect(sessionEventToHostFrames(null as unknown as AgentSessionEvent, idFor, { onError: e => errors.push(e) })).toEqual([]);
		expect(sessionEventToHostFrames({} as unknown as AgentSessionEvent, idFor, { onError: e => errors.push(e) })).toEqual([]);
		expect(
			sessionEventToHostFrames({ type: "future_event" } as unknown as AgentSessionEvent, idFor, { onError: e => errors.push(e) }),
		).toEqual([]);

		expect(errors).toHaveLength(3);
		expect(errors.every(e => e.stage === "validate")).toBe(true);
	});

	it("isolates throwing or invalid messageId callbacks and malformed message payloads", () => {
		const errors: SessionEventError[] = [];
		const validMsg = { role: "user", content: "hi", timestamp: 100 };

		const frames1 = sessionEventToHostFrames(
			{ type: "message_start", message: validMsg } as unknown as AgentSessionEvent,
			() => {
				throw new Error("session state unavailable");
			},
			{ onError: e => errors.push(e) },
		);
		expect(frames1).toEqual([]);

		const frames2 = sessionEventToHostFrames(
			{ type: "message_end", message: validMsg } as unknown as AgentSessionEvent,
			() => "",
			{ onError: e => errors.push(e) },
		);
		expect(frames2).toEqual([]);

		const frames3 = sessionEventToHostFrames(
			{ type: "message_update", message: null } as unknown as AgentSessionEvent,
			idFor,
			{ onError: e => errors.push(e) },
		);
		expect(frames3).toEqual([]);

		expect(errors.map(e => e.stage)).toEqual(["message_id", "message_id", "validate"]);
	});

	it("sanitizes non-finite, cyclic, and oversized tool payloads so frames always encode and decode cleanly", () => {
		const errors: SessionEventError[] = [];
		const cyclicArgs: Record<string, unknown> = { bad: Number.POSITIVE_INFINITY, big: 7n };
		cyclicArgs.loop = cyclicArgs;

		const frames = sessionEventToHostFrames(
			{
				type: "tool_execution_end",
				toolCallId: "call-1",
				toolName: "run_sim",
				result: { huge: "x".repeat(2000), nested: cyclicArgs },
				isError: false,
			} as unknown as AgentSessionEvent,
			idFor,
			{ maxPayloadBytes: 256, onError: e => errors.push(e) },
		);

		expect(frames).toHaveLength(1);
		const decoded = decodeHostFrame(encodeFrame(frames[0]!));
		expect(decoded.t).toBe("event");
		if (decoded.t === "event" && decoded.event.type === "tool_execution_end") {
			expect(decoded.event.result).toMatchObject({ truncated: true, field: "result", maxBytes: 256 });
		}
		expect(errors.some(e => e.stage === "sanitize")).toBe(true);

		// Cyclic/non-finite small payload passes through sanitized.
		const startFrames = sessionEventToHostFrames(
			{
				type: "tool_execution_start",
				toolCallId: "call-2",
				toolName: "peek",
				args: cyclicArgs,
			} as unknown as AgentSessionEvent,
			idFor,
		);
		expect(startFrames).toHaveLength(1);
		const decodedStart = decodeHostFrame(encodeFrame(startFrames[0]!));
		if (decodedStart.t === "event" && decodedStart.event.type === "tool_execution_start") {
			expect(decodedStart.event.args).toEqual({ bad: null, big: "7", loop: "[circular]" });
		}
	});

	it("guards question_requested out-of-range/non-finite recommended and audit_status non-finite pending", () => {
		const errors: SessionEventError[] = [];
		const qFrames = sessionEventToHostFrames(
			{
				type: "question_requested",
				sessionId: "s-1",
				toolCallId: "q-1",
				question: "Pick one",
				options: [{ label: "A" }, { label: "B" }],
				recommended: Number.NaN,
			},
			idFor,
			{ onError: e => errors.push(e) },
		);
		expect(qFrames).toHaveLength(1);
		const decodedQ = decodeHostFrame(encodeFrame(qFrames[0]!));
		expect(decodedQ).toEqual({
			t: "question-request",
			id: "q-1",
			question: "Pick one",
			options: [{ label: "A" }, { label: "B" }],
		});
		expect(errors.some(e => e.stage === "validate" && e.message.includes("recommended"))).toBe(true);

		const auditFrames = sessionEventToHostFrames(
			{
				type: "audit_status",
				sessionId: "s-1",
				state: "degraded",
				pending: Number.NaN,
				skipped: 0,
				lastError: "e".repeat(100),
			},
			idFor,
			{ maxStringChars: 20 },
		);
		expect(auditFrames).toHaveLength(1);
		const decodedAudit = decodeHostFrame(encodeFrame(auditFrames[0]!));
		expect(decodedAudit.t).toBe("event");
		if (decodedAudit.t === "event" && decodedAudit.event.type === "notice") {
			expect(decodedAudit.event.message).toContain("Audit copy degraded (0 entries pending)");
			expect(decodedAudit.event.message).toContain("truncated 80 chars");
		}
	});
});

describe("dispatchHostFrames & forwardSessionEvent listener isolation", () => {
	it("isolates throwing listeners while delivering every frame to healthy listeners and reporting diagnostics", () => {
		const errors: SessionEventError[] = [];
		const receivedByHealthy: string[] = [];

		const listeners = [
			() => {
				throw new Error("socket write failed");
			},
			(frame: HostFrame) => {
				receivedByHealthy.push(frame.t);
			},
		];

		const result = forwardSessionEvent(
			{
				type: "tool_approval_resolved",
				sessionId: "s-1",
				toolCallId: "call-9",
				toolName: "write_task",
				approved: false,
				approver: "user:1",
				reason: "nope",
			},
			idFor,
			listeners,
			{ onError: e => errors.push(e) },
		);

		expect(result.frames).toHaveLength(2);
		expect(result.delivered).toBe(2);
		expect(result.failed).toBe(2);
		expect(receivedByHealthy).toEqual(["approval-end", "event"]);
		expect(errors).toHaveLength(2);
		expect(errors.every(e => e.stage === "listener")).toBe(true);
	});

	it("snapshots listeners during dispatchHostFrames so mutations mid-dispatch do not break delivery", () => {
		const seen: string[] = [];
		const listenerSet = new Set<(frame: HostFrame) => void>();
		const first = (frame: HostFrame) => {
			seen.push(`first:${frame.t}`);
			listenerSet.delete(second);
		};
		const second = (frame: HostFrame) => {
			seen.push(`second:${frame.t}`);
		};
		listenerSet.add(first);
		listenerSet.add(second);

		const stats = dispatchHostFrames([{ t: "bye", reason: "done" }], listenerSet);
		expect(stats).toEqual({ delivered: 2, failed: 0 });
		expect(seen).toEqual(["first:bye", "second:bye"]);
	});
});
