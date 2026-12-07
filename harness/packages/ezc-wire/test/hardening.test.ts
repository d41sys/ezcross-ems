import { describe, expect, it } from "bun:test";
import {
	DEFAULT_MAX_CARRY_BYTES,
	WIRE_PROTO,
	WireDecodeError,
	NdjsonDecoder,
	decodeClientFrame,
	decodeFrame,
	decodeHostFrame,
	decodeNdjsonBuffer,
	encodeFrame,
	encodeNdjsonLine,
	tryDecodeClientFrame,
	tryDecodeHostFrame,
	type ClientFrame,
	type HostFrame,
	type WireFrame,
} from "../src/index.ts";

function expectWireError(fn: () => unknown, code: WireDecodeError["code"]): WireDecodeError {
	try {
		fn();
	} catch (err) {
		expect(err).toBeInstanceOf(WireDecodeError);
		const wireErr = err as WireDecodeError;
		expect(wireErr.code).toBe(code);
		return wireErr;
	}
	throw new Error(`Expected WireDecodeError(${code}), but function did not throw`);
}

describe("decodeNdjsonBuffer direction enforcement on trailing line", () => {
	const hostBye: HostFrame = { t: "bye", reason: "done" };
	const hostWelcome: HostFrame = { t: "welcome", proto: WIRE_PROTO };
	const clientAbort: ClientFrame = { t: "abort" };
	const clientPrompt: ClientFrame = { t: "prompt", text: "hi" };

	it("rejects trailing client frame without newline in host mode", () => {
		const buf = `${encodeNdjsonLine(hostWelcome)}${encodeFrame(clientAbort)}`;
		expectWireError(() => decodeNdjsonBuffer(buf, "host"), "unknown_frame");
	});

	it("rejects single-line client frame without newline in host mode", () => {
		expectWireError(() => decodeNdjsonBuffer(encodeFrame(clientPrompt), "host"), "unknown_frame");
	});

	it("rejects trailing host frame without newline in client mode", () => {
		const buf = `${encodeNdjsonLine(clientPrompt)}${encodeFrame(hostBye)}`;
		expectWireError(() => decodeNdjsonBuffer(buf, "client"), "unknown_frame");
	});

	it("rejects single-line host frame without newline in client mode", () => {
		expectWireError(() => decodeNdjsonBuffer(encodeFrame(hostBye), "client"), "unknown_frame");
	});

	it("accepts valid trailing frames without newline matching direction", () => {
		const hostBuf = `${encodeNdjsonLine(hostWelcome)}${encodeFrame(hostBye)}`;
		expect(decodeNdjsonBuffer(hostBuf, "host")).toEqual([hostWelcome, hostBye]);

		const clientBuf = `${encodeNdjsonLine(clientPrompt)}${encodeFrame(clientAbort)}`;
		expect(decodeNdjsonBuffer(clientBuf, "client")).toEqual([clientPrompt, clientAbort]);

		const mixedBuf = `${encodeNdjsonLine(hostWelcome)}${encodeFrame(clientAbort)}`;
		expect(decodeNdjsonBuffer(mixedBuf, "any")).toEqual([hostWelcome, clientAbort]);
	});

	it("enforces maxCarryBytes option in decodeNdjsonBuffer", () => {
		const bigPrompt: ClientFrame = { t: "prompt", text: "x".repeat(80) };
		expectWireError(
			() => decodeNdjsonBuffer(encodeFrame(bigPrompt), "client", { maxCarryBytes: 40 }),
			"malformed",
		);
	});
});

describe("NdjsonDecoder directional & non-throwing flush helpers", () => {
	const hostFrame: HostFrame = { t: "bye", reason: "eof" };
	const clientFrame: ClientFrame = { t: "abort" };

	it("returns null on empty or whitespace-only carry across all flush helpers", () => {
		const decoder = new NdjsonDecoder();
		expect(decoder.flush()).toBeNull();
		expect(decoder.flushHost()).toBeNull();
		expect(decoder.flushClient()).toBeNull();
		expect(decoder.tryFlush()).toBeNull();
		expect(decoder.tryFlushHost()).toBeNull();
		expect(decoder.tryFlushClient()).toBeNull();

		decoder.push("   \r");
		expect(decoder.flushHost()).toBeNull();
		expect(decoder.carry).toBe("");

		decoder.push(" \t ");
		expect(decoder.tryFlushClient()).toBeNull();
		expect(decoder.carry).toBe("");
	});

	it("flushHost and flushClient enforce direction and clear carry", () => {
		const decoder = new NdjsonDecoder();
		decoder.pushHost(encodeFrame(hostFrame));
		expect(decoder.flushHost()).toEqual(hostFrame);
		expect(decoder.carry).toBe("");

		decoder.pushClient(encodeFrame(clientFrame));
		expect(decoder.flushClient()).toEqual(clientFrame);
		expect(decoder.carry).toBe("");

		decoder.push(encodeFrame(clientFrame));
		expectWireError(() => decoder.flushHost(), "unknown_frame");
		expect(decoder.carry).toBe("");

		decoder.push(encodeFrame(hostFrame));
		expectWireError(() => decoder.flushClient(), "unknown_frame");
		expect(decoder.carry).toBe("");
	});

	it("tryFlush, tryFlushHost, and tryFlushClient handle valid, wrong-direction, and invalid JSON", () => {
		const decoder = new NdjsonDecoder();

		decoder.push(encodeFrame(hostFrame));
		expect(decoder.tryFlush()).toEqual({ ok: true, frame: hostFrame });
		expect(decoder.carry).toBe("");

		decoder.push(encodeFrame(hostFrame));
		expect(decoder.tryFlushHost()).toEqual({ ok: true, frame: hostFrame });
		expect(decoder.carry).toBe("");

		decoder.push(encodeFrame(clientFrame));
		const wrongHost = decoder.tryFlushHost();
		expect(wrongHost).not.toBeNull();
		expect(wrongHost?.ok).toBe(false);
		if (wrongHost && !wrongHost.ok) expect(wrongHost.error.code).toBe("unknown_frame");
		expect(decoder.carry).toBe("");

		decoder.push(encodeFrame(clientFrame));
		expect(decoder.tryFlushClient()).toEqual({ ok: true, frame: clientFrame });
		expect(decoder.carry).toBe("");

		decoder.push(encodeFrame(hostFrame));
		const wrongClient = decoder.tryFlushClient();
		expect(wrongClient).not.toBeNull();
		expect(wrongClient?.ok).toBe(false);
		if (wrongClient && !wrongClient.ok) expect(wrongClient.error.code).toBe("unknown_frame");
		expect(decoder.carry).toBe("");

		decoder.push("{truncated");
		const invalidJson = decoder.tryFlush();
		expect(invalidJson).not.toBeNull();
		expect(invalidJson?.ok).toBe(false);
		if (invalidJson && !invalidJson.ok) expect(invalidJson.error.code).toBe("invalid_json");
		expect(decoder.carry).toBe("");
	});

	it("treats literal JSON null trailing payload as not_object rather than empty EOF", () => {
		const decoder = new NdjsonDecoder();
		decoder.push("null");
		expectWireError(() => decoder.flush(), "not_object");
		expect(decoder.carry).toBe("");

		decoder.push("null");
		const r = decoder.tryFlushHost();
		expect(r).not.toBeNull();
		expect(r?.ok).toBe(false);
		if (r && !r.ok) expect(r.error.code).toBe("not_object");
		expect(decoder.carry).toBe("");
	});
});

describe("NdjsonDecoder maxCarryBytes, CRLF, and mid-batch carry consistency", () => {
	it("defaults maxCarryBytes to 4 MiB and validates constructor options", () => {
		expect(DEFAULT_MAX_CARRY_BYTES).toBe(4 * 1024 * 1024);
		expect(new NdjsonDecoder().maxCarryBytes).toBe(DEFAULT_MAX_CARRY_BYTES);

		for (const invalid of [0, -1, -100, 1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, Number.MAX_SAFE_INTEGER + 1]) {
			expect(() => new NdjsonDecoder({ maxCarryBytes: invalid })).toThrow(RangeError);
		}
	});

	it("rejects unbounded chunks without newline across push, pushRaw, pushHost, pushClient and clears carry", () => {
		const methods: Array<["push" | "pushRaw" | "pushHost" | "pushClient", WireFrame]> = [
			["push", { t: "bye" }],
			["pushRaw", { t: "bye" }],
			["pushHost", { t: "bye" }],
			["pushClient", { t: "abort" }],
		];

		for (const [method, recoveryFrame] of methods) {
			const decoder = new NdjsonDecoder({ maxCarryBytes: 24 });
			expect(decoder[method]("a".repeat(12))).toEqual([]);
			expect(decoder[method]("b".repeat(12))).toEqual([]);
			expect(decoder.carry).toBe("a".repeat(12) + "b".repeat(12));

			const err = expectWireError(() => decoder[method]("c"), "malformed");
			expect(err.message).toContain("maxCarryBytes");
			expect(decoder.carry).toBe("");

			// Remainder of the oversized line up to the next newline is discarded,
			// then the decoder recovers cleanly for subsequent lines.
			expect(decoder[method](encodeNdjsonLine(recoveryFrame))).toEqual([]);
			expect(decoder[method](encodeNdjsonLine(recoveryFrame))).toEqual([recoveryFrame]);
		}
	});

	it("returns malformed DecodeResult and resets carry on overflow in tryPush, tryPushHost, tryPushClient", () => {
		const hostBye: HostFrame = { t: "bye" };
		const clientAbort: ClientFrame = { t: "abort" };

		for (const [method, recovery] of [
			["tryPush", hostBye],
			["tryPushHost", hostBye],
			["tryPushClient", clientAbort],
		] as const) {
			const decoder = new NdjsonDecoder({ maxCarryBytes: 24 });
			expect(decoder[method]("x".repeat(15))).toEqual([]);
			const overflow = decoder[method]("y".repeat(15));
			expect(overflow).toHaveLength(1);
			expect(overflow[0]?.ok).toBe(false);
			if (overflow[0] && !overflow[0].ok) {
				expect(overflow[0].error.code).toBe("malformed");
				expect(overflow[0].error.message).toContain("maxCarryBytes");
			}
			expect(decoder.carry).toBe("");

			// Remainder of the oversized line up to the next newline is discarded,
			// then subsequent frames decode normally.
			expect(decoder[method](encodeNdjsonLine(recovery))).toEqual([]);
			const recovered = decoder[method](encodeNdjsonLine(recovery));
			expect(recovered).toEqual([{ ok: true, frame: recovery }]);
		}
	});

	it("discards remainder of oversized chunked NDJSON lines until newline to prevent frame smuggling", () => {
		const oversizedPrefix = `{"t":"prompt","text":"${"x".repeat(20)}`;
		const smuggledTail = '{"t":"abort"}\n';
		const nextValid = '{"t":"abort"}\n';

		// tryPush path
		const tryDecoder = new NdjsonDecoder({ maxCarryBytes: 32 });
		const r1 = tryDecoder.tryPush(oversizedPrefix);
		expect(r1).toHaveLength(1);
		expect(r1[0]?.ok).toBe(false);
		if (r1[0] && !r1[0].ok) {
			expect(r1[0].error.code).toBe("malformed");
			expect(r1[0].error.message).toContain("maxCarryBytes");
		}
		expect(tryDecoder.carry).toBe("");

		const r2 = tryDecoder.tryPush(smuggledTail);
		expect(r2).toEqual([]);
		expect(tryDecoder.carry).toBe("");

		const r3 = tryDecoder.tryPush(nextValid);
		expect(r3).toEqual([{ ok: true, frame: { t: "abort" } }]);

		// push path
		const pushDecoder = new NdjsonDecoder({ maxCarryBytes: 32 });
		expectWireError(() => pushDecoder.push(oversizedPrefix), "malformed");
		expect(pushDecoder.carry).toBe("");
		expect(pushDecoder.push(smuggledTail)).toEqual([]);
		expect(pushDecoder.carry).toBe("");
		expect(pushDecoder.push(nextValid)).toEqual([{ t: "abort" }]);
	});

	it("discards across multiple chunks without newline and recovers on the next line in the same chunk", () => {
		// tryPush multi-chunk discard + same-chunk recovery
		const tryDecoder = new NdjsonDecoder({ maxCarryBytes: 24 });
		const overflow = tryDecoder.tryPush(`{"t":"bye"}\n${"a".repeat(30)}`);
		expect(overflow).toHaveLength(2);
		expect(overflow[0]).toEqual({ ok: true, frame: { t: "bye" } });
		expect(overflow[1]?.ok).toBe(false);
		if (overflow[1] && !overflow[1].ok) expect(overflow[1].error.code).toBe("malformed");

		expect(tryDecoder.tryPush("b".repeat(100))).toEqual([]);
		expect(tryDecoder.tryPush('{"t":"abort"}')).toEqual([]);
		expect(tryDecoder.carry).toBe("");

		const resumed = tryDecoder.tryPush('tail-of-oversized\r\n{"t":"bye"}\n');
		expect(resumed).toEqual([{ ok: true, frame: { t: "bye" } }]);
		expect(tryDecoder.carry).toBe("");

		// push multi-chunk discard + same-chunk recovery
		const pushDecoder = new NdjsonDecoder({ maxCarryBytes: 24 });
		expectWireError(() => pushDecoder.push("a".repeat(30)), "malformed");
		expect(pushDecoder.push("b".repeat(100))).toEqual([]);
		expect(pushDecoder.push('{"t":"abort"}')).toEqual([]);
		expect(pushDecoder.carry).toBe("");

		expect(pushDecoder.push('tail-of-oversized\n{"t":"abort"}\n')).toEqual([{ t: "abort" }]);
		expect(pushDecoder.carry).toBe("");
	});

	it("clears discarding state on flush, tryFlush, and reset", () => {
		const d1 = new NdjsonDecoder({ maxCarryBytes: 20 });
		expectWireError(() => d1.push("x".repeat(25)), "malformed");
		expect(d1.push('{"t":"abort"}')).toEqual([]);
		expect(d1.flush()).toBeNull();
		expect(d1.carry).toBe("");
		expect(d1.push('{"t":"abort"}\n')).toEqual([{ t: "abort" }]);

		const d2 = new NdjsonDecoder({ maxCarryBytes: 20 });
		const err = d2.tryPush("x".repeat(25));
		expect(err).toHaveLength(1);
		expect(err[0]?.ok).toBe(false);
		expect(d2.tryPush('{"t":"bye"}')).toEqual([]);
		expect(d2.tryFlush()).toBeNull();
		expect(d2.carry).toBe("");
		expect(d2.tryPush('{"t":"bye"}\n')).toEqual([{ ok: true, frame: { t: "bye" } }]);

		const d3 = new NdjsonDecoder({ maxCarryBytes: 20 });
		expectWireError(() => d3.push("x".repeat(25)), "malformed");
		d3.reset();
		expect(d3.push('{"t":"bye"}\n')).toEqual([{ t: "bye" }]);
	});

	it("counts UTF-8 bytes rather than UTF-16 code units", () => {
		const decoder = new NdjsonDecoder({ maxCarryBytes: 10 });
		// 3 four-byte emoji = 12 UTF-8 bytes (only 6 UTF-16 code units).
		expectWireError(() => decoder.push("🔥".repeat(3)), "malformed");
		expect(decoder.carry).toBe("");
	});

	it("allows multi-line chunks larger than maxCarryBytes when each line fits", () => {
		const decoder = new NdjsonDecoder({ maxCarryBytes: 24 });
		const frames: HostFrame[] = [{ t: "bye" }, { t: "bye" }, { t: "bye" }, { t: "bye" }];
		const batch = frames.map(encodeNdjsonLine).join("");
		expect(Buffer.byteLength(batch, "utf8")).toBeGreaterThan(24);
		expect(decoder.pushHost(batch)).toEqual(frames);
		expect(decoder.carry).toBe("");
	});

	it("recovers cleanly after an oversized complete line in tryPush", () => {
		const decoder = new NdjsonDecoder({ maxCarryBytes: 24 });
		const results = decoder.tryPush(`${"z".repeat(40)}\n{"t":"bye"}\n`);
		expect(results).toHaveLength(2);
		expect(results[0]?.ok).toBe(false);
		if (results[0] && !results[0].ok) expect(results[0].error.code).toBe("malformed");
		expect(results[1]).toEqual({ ok: true, frame: { t: "bye" } });
		expect(decoder.carry).toBe("");
	});

	it("handles CRLF lines including split across chunk boundaries", () => {
		const decoder = new NdjsonDecoder();
		const a: ClientFrame = { t: "abort" };
		const b: ClientFrame = { t: "new_session" };

		expect(decoder.pushClient(`${encodeFrame(a)}\r`)).toEqual([]);
		expect(decoder.pushClient(`\n\r\n${encodeFrame(b)}\r\n`)).toEqual([a, b]);
		expect(decoder.carry).toBe("");

		const trailing: HostFrame = { t: "bye" };
		expect(decoder.pushHost(`${encodeFrame(trailing)}\r`)).toEqual([]);
		expect(decoder.flushHost()).toEqual(trailing);
		expect(decoder.carry).toBe("");
	});

	it("leaves carry cleared when pushRaw or pushHost throws mid-batch", () => {
		const decoder = new NdjsonDecoder();
		decoder.pushRaw('{"t":');
		expectWireError(() => decoder.pushRaw('"bye"}\n{not-json}\n{"t":"partial'), "invalid_json");
		expect(decoder.carry).toBe("");

		// Wrong-direction frame before trailing partial must also leave carry clean.
		expectWireError(() => decoder.pushHost('{"t":"abort"}\n{"t":"partial'), "unknown_frame");
		expect(decoder.carry).toBe("");

		expect(decoder.pushHost('{"t":"bye"}\n')).toEqual([{ t: "bye" }]);
	});
});

describe("prototype-pollution stripping & own-property boundary checks", () => {
	function assertCleanPlainObject(obj: unknown): void {
		expect(typeof obj).toBe("object");
		expect(obj).not.toBeNull();
		expect(Object.getPrototypeOf(obj)).toBe(Object.prototype);
		expect(Object.hasOwn(obj as object, "__proto__")).toBe(false);
		expect(Object.hasOwn(obj as object, "constructor")).toBe(false);
		expect(Object.hasOwn(obj as object, "prototype")).toBe(false);
	}

	it("strips __proto__, constructor, and prototype recursively from toolCall.arguments and toolResult.details", () => {
		const toolCallJson = JSON.stringify({
			t: "event",
			event: {
				type: "message_end",
				message: {
					role: "assistant",
					model: "m",
					stopReason: "toolUse",
					timestamp: 1000,
					content: [
						{
							type: "toolCall",
							id: "c1",
							name: "run",
							arguments: JSON.parse(
								'{"safe":1,"__proto__":{"polluted":true},"constructor":{"bad":1},"prototype":{"bad":2},"nested":{"__proto__":{"x":1},"ok":"yes","arr":[{"__proto__":{"y":2},"constructor":"bad","keep":3}]}}',
							),
						},
					],
				},
			},
		});

		const decodedCall = decodeHostFrame(toolCallJson);
		expect(decodedCall.t).toBe("event");
		if (decodedCall.t === "event" && decodedCall.event.type === "message_end" && decodedCall.event.message.role === "assistant") {
			const block = decodedCall.event.message.content[0];
			expect(block?.type).toBe("toolCall");
			if (block?.type === "toolCall") {
				assertCleanPlainObject(block.arguments);
				expect(block.arguments).toEqual({
					safe: 1,
					nested: { ok: "yes", arr: [{ keep: 3 }] },
				});
				const nested = block.arguments.nested as { arr: unknown[] };
				assertCleanPlainObject(nested);
				assertCleanPlainObject(nested.arr[0]);
			}
		}

		const rawToolResult =
			'{"t":"event","event":{"type":"message_end","message":{"role":"toolResult","toolCallId":"c1","toolName":"run","content":[{"type":"text","text":"ok"}],"isError":false,"timestamp":1001,"details":{"__proto__":{"pwn":true},"constructor":{"x":1},"prototype":{"y":2},"deep":[{"__proto__":{"z":3},"v":42}]}}}}';
		const decodedResult = decodeHostFrame(rawToolResult);
		if (decodedResult.t === "event" && decodedResult.event.type === "message_end" && decodedResult.event.message.role === "toolResult") {
			assertCleanPlainObject(decodedResult.event.message.details);
			expect(decodedResult.event.message.details).toEqual({ deep: [{ v: 42 }] });
			const details = decodedResult.event.message.details as { deep: unknown[] };
			assertCleanPlainObject(details.deep[0]);
		}

		expect(({} as Record<string, unknown>).polluted).toBeUndefined();
		expect(({} as Record<string, unknown>).pwn).toBeUndefined();
	});

	it("strips polluted keys from tool events, approval-request, outcome, and snapshot activeTools", () => {
		const poison = '{"__proto__":{"evil":1},"constructor":{"evil":2},"prototype":{"evil":3},"ok":true}';

		const approval = decodeHostFrame(
			`{"t":"approval-request","id":"a1","toolCallId":"c1","toolName":"dispatch","args":${poison}}`,
		);
		expect(approval.t).toBe("approval-request");
		if (approval.t === "approval-request") {
			assertCleanPlainObject(approval.args);
			expect(approval.args).toEqual({ ok: true });
		}

		const outcome = decodeHostFrame(
			`{"t":"outcome","outcome":"ok","data":${poison},"units":${poison}}`,
		);
		expect(outcome.t).toBe("outcome");
		if (outcome.t === "outcome") {
			assertCleanPlainObject(outcome.data);
			assertCleanPlainObject(outcome.units);
			expect(outcome.data).toEqual({ ok: true });
			expect(outcome.units).toEqual({ ok: true });
		}

		const toolEnd = decodeHostFrame(
			`{"t":"event","event":{"type":"tool_execution_end","toolCallId":"c1","toolName":"sim","result":${poison}}}`,
		);
		if (toolEnd.t === "event" && toolEnd.event.type === "tool_execution_end") {
			assertCleanPlainObject(toolEnd.event.result);
			expect(toolEnd.event.result).toEqual({ ok: true });
		}

		const snapshot = decodeHostFrame(
			`{"t":"snapshot","sessionId":"s1","isStreaming":true,"messages":[],"activeTools":[{"toolCallId":"c1","toolName":"sim","args":${poison}}]}`,
		);
		if (snapshot.t === "snapshot") {
			assertCleanPlainObject(snapshot.activeTools[0]?.args);
			expect(snapshot.activeTools[0]?.args).toEqual({ ok: true });
		}

		const stateWithPoison = decodeHostFrame(
			'{"t":"state","__proto__":{"evil":1},"state":{"__proto__":{"evil":2},"isStreaming":false,"queuedMessageCount":0,"model":{"__proto__":{"evil":3},"id":"m","name":"M","provider":"p","contextWindow":1000},"contextUsage":{"constructor":{"evil":4},"tokens":10,"contextWindow":1000,"percent":1}}}',
		);
		assertCleanPlainObject(stateWithPoison);
		if (stateWithPoison.t === "state") {
			assertCleanPlainObject(stateWithPoison.state);
			assertCleanPlainObject(stateWithPoison.state.model);
			assertCleanPlainObject(stateWithPoison.state.contextUsage);
		}
	});

	it("rejects inherited prototype properties on frame and required fields", () => {
		const inheritedFrame = Object.create({ t: "abort" });
		expectWireError(() => decodeClientFrame(inheritedFrame), "missing_tag");

		const inheritedArgs = Object.assign(Object.create({ args: { x: 1 } }), {
			t: "approval-request",
			id: "a1",
			toolCallId: "c1",
			toolName: "run",
		});
		expectWireError(() => decodeHostFrame(inheritedArgs), "malformed");

		const inheritedResult = Object.assign(Object.create({ result: { ok: true } }), {
			type: "tool_execution_end",
			toolCallId: "c1",
			toolName: "run",
		});
		expectWireError(() => decodeHostFrame({ t: "event", event: inheritedResult }), "malformed");
	});

	it("rejects cyclic in-memory payloads cleanly while allowing shared non-cyclic references", () => {
		const cyclic: Record<string, unknown> = { a: 1 };
		cyclic.self = cyclic;
		expectWireError(
			() =>
				decodeHostFrame({
					t: "approval-request",
					id: "a1",
					toolCallId: "c1",
					toolName: "run",
					args: cyclic,
				}),
			"malformed",
		);

		const shared = { k: 7 };
		const decoded = decodeHostFrame({
			t: "approval-request",
			id: "a1",
			toolCallId: "c1",
			toolName: "run",
			args: { first: shared, second: shared },
		});
		expect(decoded.t).toBe("approval-request");
		if (decoded.t === "approval-request") {
			expect(decoded.args).toEqual({ first: { k: 7 }, second: { k: 7 } });
		}
	});
});

describe("integer proto and numeric bounds", () => {
	it("rejects non-integer proto values as malformed before proto_mismatch", () => {
		for (const badProto of [1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, "2", null]) {
			const h = tryDecodeHostFrame({ t: "welcome", proto: badProto });
			expect(h.ok).toBe(false);
			if (!h.ok) expect(h.error.code).toBe("malformed");

			const c = tryDecodeClientFrame({ t: "hello", proto: badProto });
			expect(c.ok).toBe(false);
			if (!c.ok) expect(c.error.code).toBe("malformed");
		}
	});

	it("still reports proto_mismatch for wrong integer proto values", () => {
		const h = tryDecodeHostFrame({ t: "welcome", proto: WIRE_PROTO + 1 });
		expect(h.ok).toBe(false);
		if (!h.ok) expect(h.error.code).toBe("proto_mismatch");

		const c = tryDecodeClientFrame({ t: "hello", proto: WIRE_PROTO - 1 });
		expect(c.ok).toBe(false);
		if (!c.ok) expect(c.error.code).toBe("proto_mismatch");
	});

	it("rejects negative or fractional queuedMessageCount and recommended", () => {
		expectWireError(
			() => decodeHostFrame({ t: "state", state: { isStreaming: false, queuedMessageCount: -1 } }),
			"malformed",
		);
		expectWireError(
			() => decodeHostFrame({ t: "state", state: { isStreaming: false, queuedMessageCount: 1.5 } }),
			"malformed",
		);
		expectWireError(
			() =>
				decodeHostFrame({
					t: "question-request",
					id: "q1",
					question: "pick?",
					options: [{ label: "a" }],
					recommended: -1,
				}),
			"malformed",
		);
		expectWireError(
			() =>
				decodeHostFrame({
					t: "question-request",
					id: "q1",
					question: "pick?",
					options: [{ label: "a" }],
					recommended: 0.5,
				}),
			"malformed",
		);
	});
});

describe("safe encodeFrame and encodeNdjsonLine", () => {
	it("rejects NaN, Infinity, and -Infinity anywhere inside a frame", () => {
		const badFrames: WireFrame[] = [
			{ t: "hello", proto: Number.NaN },
			{ t: "welcome", proto: Number.POSITIVE_INFINITY },
			{ t: "state", state: { isStreaming: false, queuedMessageCount: Number.NEGATIVE_INFINITY } },
			{
				t: "approval-request",
				id: "a1",
				toolCallId: "c1",
				toolName: "run",
				args: { nested: { ratio: Number.NaN } },
			},
			{
				t: "outcome",
				outcome: "ok",
				data: { values: [1, Number.POSITIVE_INFINITY, 3] },
			},
			{
				t: "outcome",
				outcome: "ok",
				data: { values: [1, Number.NEGATIVE_INFINITY] },
			},
		];

		for (const frame of badFrames) {
			expectWireError(() => encodeFrame(frame), "malformed");
			expectWireError(() => encodeNdjsonLine(frame), "malformed");
		}
	});

	it("rejects non-object / undefined values passed to encodeFrame", () => {
		expectWireError(() => encodeFrame(undefined as unknown as WireFrame), "malformed");
		expectWireError(() => encodeFrame(null as unknown as WireFrame), "malformed");
		expectWireError(() => encodeFrame([] as unknown as WireFrame), "malformed");
	});

	it("escapes embedded newlines in string fields so encodeNdjsonLine stays single-line and round-trips", () => {
		const frame: ClientFrame = { t: "prompt", text: "line1\nline2\r\nline3\rline4" };
		const line = encodeNdjsonLine(frame);
		expect(line.endsWith("\n")).toBe(true);
		const body = line.slice(0, -1);
		expect(body.includes("\n")).toBe(false);
		expect(body.includes("\r")).toBe(false);
		expect(decodeClientFrame(body)).toEqual(frame);
		expect(decodeFrame(body)).toEqual(frame);
		expect(decodeNdjsonBuffer(line, "client")).toEqual([frame]);
	});
});
