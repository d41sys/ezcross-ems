import { describe, expect, it } from "bun:test";
import {
	WIRE_PROTO,
	WireDecodeError,
	NdjsonDecoder,
	decodeNdjsonBuffer,
	encodeNdjsonLine,
	encodeFrame,
	type ClientFrame,
	type HostFrame,
} from "../src/index.ts";

describe("NdjsonDecoder partial chunk reassembly", () => {
	it("reassembles across many tiny chunks", () => {
		const decoder = new NdjsonDecoder();
		const a: HostFrame = { t: "event", event: { type: "agent_start" } };
		const b: HostFrame = { t: "event", event: { type: "agent_end" } };
		const payload = encodeNdjsonLine(a) + encodeNdjsonLine(b);

		const out: HostFrame[] = [];
		for (const ch of payload) {
			out.push(...decoder.pushHost(ch));
		}
		expect(out).toEqual([a, b]);
		expect(decoder.carry).toBe("");
	});

	it("skips blank lines between frames", () => {
		const decoder = new NdjsonDecoder();
		const frame: ClientFrame = { t: "abort" };
		const frames = decoder.pushClient(`\n\n${encodeNdjsonLine(frame)}\n`);
		expect(frames).toEqual([frame]);
	});

	it("throws on invalid complete JSON lines", () => {
		const decoder = new NdjsonDecoder();
		expect(() => decoder.push("{not-json}\n")).toThrow(WireDecodeError);
	});

	it("tryPush returns failed results without throwing", () => {
		const decoder = new NdjsonDecoder();
		const ok: HostFrame = { t: "error", message: "x" };
		const results = decoder.tryPush(`${encodeNdjsonLine(ok)}{bad}\n{"t":"teleport"}\n`);
		expect(results).toHaveLength(3);
		expect(results[0]?.ok).toBe(true);
		expect(results[1]?.ok).toBe(false);
		expect(results[2]?.ok).toBe(false);
		if (!results[1]?.ok) expect(results[1].error.code).toBe("invalid_json");
		if (!results[2]?.ok) expect(results[2].error.code).toBe("unknown_frame");
	});

	it("flush parses trailing payload without newline at EOF", () => {
		const decoder = new NdjsonDecoder();
		const frame: ClientFrame = { t: "hello", proto: WIRE_PROTO };
		expect(decoder.push(encodeFrame(frame))).toEqual([]);
		expect(decoder.flush()).toEqual(frame);
		expect(decoder.carry).toBe("");
	});
});

describe("decodeNdjsonBuffer", () => {
	it("decodes a multi-frame buffer", () => {
		const frames: HostFrame[] = [
			{ t: "welcome", proto: WIRE_PROTO },
			{ t: "state", state: { isStreaming: false, queuedMessageCount: 0 } },
			{ t: "bye" },
		];
		const text = frames.map(encodeNdjsonLine).join("");
		expect(decodeNdjsonBuffer(text, "host")).toEqual(frames);
	});
});
