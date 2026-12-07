import { describe, expect, it } from "bun:test";
import {
	AnthropicWireAccumulator,
	parseAnthropicBlockIndex,
	parseAnthropicContentBlock,
	parseAnthropicDelta,
	parseAnthropicStreamEvent,
	parseAnthropicStreamEventJson,
	parseAnthropicToolInputJson,
	sanitizeAnthropicObject,
	sanitizeAnthropicUsage,
} from "../src/providers/anthropic-wire.ts";
import {
	OpenAIChatWireAccumulator,
	parseOpenAIChatChunk,
	parseOpenAIChatChunkJson,
	parseOpenAIChatSseData,
	parseOpenAIChoice,
	parseOpenAIChunkError,
	parseOpenAIIndex,
	parseOpenAIToolArguments,
	parseOpenAIToolCallDelta,
	sanitizeOpenAIObject,
	sanitizeOpenAIUsage,
} from "../src/providers/openai-chat-wire.ts";
import { emptyUsage, type AssistantMessage } from "../src/types.ts";
import { AssistantMessageEventStreamImpl, EventStream } from "../src/utils/event-stream.ts";
import { readServerSentEvents } from "../src/utils/sse.ts";
import { chunkedBody, fixture } from "./helpers.ts";
import { openaiFixture } from "./openai-server.ts";

function makeAssistantMessage(stopReason: AssistantMessage["stopReason"] = "stop"): AssistantMessage {
	return {
		role: "assistant",
		content: [{ type: "text", text: "ok" }],
		api: "anthropic-messages",
		provider: "anthropic",
		model: "claude-sonnet-4-5",
		usage: emptyUsage(),
		stopReason,
		timestamp: 1,
	};
}

describe("anthropic-wire hardening", () => {
	it("rejects malformed, truncated, and non-object JSON frames without throwing", () => {
		const badInputs = [
			"",
			"{",
			'{"type":"message_start"',
			"null",
			"true",
			"42",
			'"string-frame"',
			"[]",
			'[{"type":"ping"}]',
			"{}",
			'{"type":123}',
			'{"type":"unknown_future_event"}',
		];
		for (const input of badInputs) {
			const res = parseAnthropicStreamEventJson(input);
			expect(res.ok).toBe(false);
		}
		expect(parseAnthropicStreamEvent(null).ok).toBe(false);
		expect(parseAnthropicStreamEvent(undefined).ok).toBe(false);
		expect(parseAnthropicStreamEvent([1, 2]).ok).toBe(false);
	});

	it("validates block indices strictly (rejects negative, NaN, Infinity, floats, strings)", () => {
		expect(parseAnthropicBlockIndex(0)).toBe(0);
		expect(Object.is(parseAnthropicBlockIndex(-0), 0)).toBe(true);
		expect(parseAnthropicBlockIndex(7)).toBe(7);

		for (const bad of [-1, -100, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 1.5, "0", null, undefined, Number.MAX_SAFE_INTEGER + 1]) {
			expect(parseAnthropicBlockIndex(bad)).toBeUndefined();
			expect(parseAnthropicStreamEvent({ type: "content_block_stop", index: bad }).ok).toBe(false);
		}
	});

	it("sanitizes usage counters by dropping negative, non-finite, fractional, and non-numeric values", () => {
		expect(sanitizeAnthropicUsage(null)).toBeUndefined();
		expect(sanitizeAnthropicUsage([])).toBeUndefined();
		expect(sanitizeAnthropicUsage("bad")).toBeUndefined();

		const clean = sanitizeAnthropicUsage({
			input_tokens: 120,
			output_tokens: -5,
			cache_read_input_tokens: Number.NaN,
			cache_creation_input_tokens: Number.POSITIVE_INFINITY,
		});
		expect(clean).toEqual({ input_tokens: 120 });

		const fractionalAndNegZero = sanitizeAnthropicUsage({
			input_tokens: -0,
			output_tokens: 12.7,
			cache_read_input_tokens: Number.NEGATIVE_INFINITY,
			cache_creation_input_tokens: "42",
		});
		expect(fractionalAndNegZero).toEqual({ input_tokens: 0 });
		expect(Object.is(fractionalAndNegZero?.input_tokens, 0)).toBe(true);

		expect(
			parseAnthropicStreamEvent({
				type: "message_start",
				message: { id: "m1", model: "claude", usage: "not-an-object" },
			}).ok,
		).toBe(false);
	});

	it("rejects malformed content_block and delta shapes", () => {
		expect(parseAnthropicContentBlock(null)).toBeUndefined();
		expect(parseAnthropicContentBlock({ type: "text", text: 123 })).toBeUndefined();
		expect(parseAnthropicContentBlock({ type: "thinking", thinking: "ok", signature: 99 })).toBeUndefined();
		expect(parseAnthropicContentBlock({ type: "redacted_thinking", data: null })).toBeUndefined();
		expect(parseAnthropicContentBlock({ type: "tool_use", id: "t1", name: "fn", input: ["not-object"] })).toBeUndefined();
		expect(parseAnthropicContentBlock({ type: "tool_use", id: "t1", name: 42, input: {} })).toBeUndefined();
		expect(parseAnthropicContentBlock({ type: "mystery" })).toBeUndefined();

		expect(parseAnthropicDelta(null)).toBeUndefined();
		expect(parseAnthropicDelta({ type: "text_delta", text: null })).toBeUndefined();
		expect(parseAnthropicDelta({ type: "thinking_delta", thinking: 1 })).toBeUndefined();
		expect(parseAnthropicDelta({ type: "signature_delta", signature: {} })).toBeUndefined();
		expect(parseAnthropicDelta({ type: "input_json_delta", partial_json: [] })).toBeUndefined();
		expect(parseAnthropicDelta({ type: "other_delta" })).toBeUndefined();

		expect(
			parseAnthropicStreamEvent({
				type: "message_delta",
				delta: { stop_reason: 42 },
			}).ok,
		).toBe(false);
		expect(parseAnthropicStreamEvent({ type: "error", error: { type: "api_error" } }).ok).toBe(false);
	});

	it("strips prototype-pollution keys across top-level frames, tool_use input, and nested structures", () => {
		const pollutedJson =
			'{"type":"content_block_start","index":0,"__proto__":{"polluted":true},"constructor":{"prototype":{"evil":1}},"content_block":{"type":"tool_use","id":"t1","name":"run","input":{"safe":"ok","__proto__":{"p1":true},"nested":{"constructor":{"p2":true},"prototype":{"p3":true},"arr":[{"__proto__":{"p4":true},"k":"v"}]}}}}';
		const parsed = parseAnthropicStreamEventJson(pollutedJson);
		expect(parsed.ok).toBe(true);
		if (!parsed.ok || parsed.value.type !== "content_block_start" || parsed.value.content_block.type !== "tool_use") {
			throw new Error("expected sanitized tool_use block");
		}
		const input = parsed.value.content_block.input;
		expect(input).toEqual({ safe: "ok", nested: { arr: [{ k: "v" }] } });
		expect(Object.hasOwn(input, "__proto__")).toBe(false);
		expect(Object.hasOwn(input, "constructor")).toBe(false);
		expect(Object.hasOwn(input, "prototype")).toBe(false);
		expect(({} as Record<string, unknown>).polluted).toBeUndefined();
		expect(({} as Record<string, unknown>).evil).toBeUndefined();
		expect(({} as Record<string, unknown>).p1).toBeUndefined();

		// Inherited prototype property must not pass as an own event type.
		const protoType = Object.create({ type: "ping" });
		expect(parseAnthropicStreamEvent(protoType).ok).toBe(false);

		// Circular references and excessive depth do not throw.
		const circular: Record<string, unknown> = { ok: 1 };
		circular.self = circular;
		expect(sanitizeAnthropicObject(circular)).toEqual({ ok: 1 });
	});

	it("safely parses valid, empty, truncated, non-object, and polluted tool-use input JSON", () => {
		expect(parseAnthropicToolInputJson("")).toEqual({ ok: true, value: {} });
		expect(parseAnthropicToolInputJson("   ")).toEqual({ ok: true, value: {} });

		const good = parseAnthropicToolInputJson('{"site":"Bengtsfors","__proto__":{"bad":1},"horizon_h":24}');
		expect(good.ok).toBe(true);
		if (good.ok) {
			expect(good.value).toEqual({ site: "Bengtsfors", horizon_h: 24 });
			expect(Object.hasOwn(good.value, "__proto__")).toBe(false);
		}

		const truncated = parseAnthropicToolInputJson('{"site":"Bengt');
		expect(truncated.ok).toBe(false);
		if (!truncated.ok) expect(truncated.rawJson).toBe('{"site":"Bengt');

		const nonObject = parseAnthropicToolInputJson('["array-not-object"]');
		expect(nonObject.ok).toBe(false);
	});

	it("accumulates out-of-order blocks, guards duplicate/missing/mismatched indices, and survives poisoned frames", () => {
		const acc = new AnthropicWireAccumulator();

		expect(
			acc.apply({
				type: "message_start",
				message: {
					id: "msg_1",
					model: "claude-sonnet-4-5",
					usage: { input_tokens: 100, output_tokens: 5, cache_read_input_tokens: -10, cache_creation_input_tokens: Number.NaN },
				},
			}).ok,
		).toBe(true);
		expect(acc.usage).toEqual({ input: 100, output: 5, cacheRead: 0, cacheWrite: 0, totalTokens: 105 });

		// Out-of-order block indices (2 before 0) are tracked safely without collisions.
		expect(acc.apply({ type: "content_block_start", index: 2, content_block: { type: "tool_use", id: "t2", name: "fn", input: {} } }).ok).toBe(true);
		expect(acc.apply({ type: "content_block_start", index: 0, content_block: { type: "text", text: "" } }).ok).toBe(true);

		// Duplicate start on index 0 is rejected without overwriting existing state.
		expect(acc.apply({ type: "content_block_start", index: 0, content_block: { type: "text", text: "overwrite" } }).ok).toBe(false);

		// Delta on unstarted index 99 is rejected.
		expect(acc.apply({ type: "content_block_delta", index: 99, delta: { type: "text_delta", text: "ghost" } }).ok).toBe(false);

		// Mismatched delta type (input_json_delta targeting text block) is rejected.
		expect(acc.apply({ type: "content_block_delta", index: 0, delta: { type: "input_json_delta", partial_json: "{}" } }).ok).toBe(false);

		// Valid deltas + malformed JSON frame in the middle do not corrupt accumulated state.
		expect(acc.apply({ type: "content_block_delta", index: 0, delta: { type: "text_delta", text: "Hello" } }).ok).toBe(true);
		expect(acc.applyJson("{broken")).toEqual(expect.objectContaining({ ok: false }));
		expect(acc.apply({ type: "content_block_delta", index: 2, delta: { type: "input_json_delta", partial_json: '{"unclosed":' } }).ok).toBe(true);

		// Stop blocks and reject post-stop delta + duplicate stop.
		expect(acc.apply({ type: "content_block_stop", index: 0 }).ok).toBe(true);
		expect(acc.apply({ type: "content_block_stop", index: 0 }).ok).toBe(false);
		expect(acc.apply({ type: "content_block_delta", index: 0, delta: { type: "text_delta", text: " late" } }).ok).toBe(false);
		expect(acc.apply({ type: "content_block_stop", index: 2 }).ok).toBe(true);
		expect(acc.apply({ type: "content_block_stop", index: 77 }).ok).toBe(false);

		// Poisoned usage update leaves valid counters intact.
		expect(
			acc.apply({
				type: "message_delta",
				delta: { stop_reason: "tool_use" },
				usage: { output_tokens: Number.POSITIVE_INFINITY },
			}).ok,
		).toBe(true);
		expect(acc.usage.output).toBe(5);
		expect(acc.stopReason).toBe("tool_use");

		const ordered = acc.orderedBlocks();
		expect(ordered.map((b) => b.index)).toEqual([0, 2]);
		expect(ordered[0]).toMatchObject({ type: "text", text: "Hello", stopped: true });
		expect(ordered[1]).toMatchObject({ type: "tool_use", id: "t2", input: {}, stopped: true });
		if (ordered[1]?.type === "tool_use") {
			expect(ordered[1].inputParseError).toBeDefined();
		}
	});

	it("replays real Anthropic SSE fixtures split across 1-byte chunks with full parity", async () => {
		const raw = await fixture("tool-use.sse");
		const acc = new AnthropicWireAccumulator();
		for await (const sse of readServerSentEvents(chunkedBody(raw, 1))) {
			const res = acc.applyJson(sse.data);
			expect(res.ok).toBe(true);
		}
		expect(acc.sawStop).toBe(true);
		expect(acc.stopReason).toBe("tool_use");
		expect(acc.usage).toEqual({ input: 310, output: 89, cacheRead: 0, cacheWrite: 0, totalTokens: 399 });
		const blocks = acc.orderedBlocks();
		expect(blocks).toHaveLength(2);
		expect(blocks[0]).toMatchObject({ type: "text", text: "Checking the forecast.", stopped: true });
		expect(blocks[1]).toMatchObject({
			type: "tool_use",
			id: "toolu_01A09q90qw90lq917835lq9",
			name: "get_forecast",
			input: { site: "Bengtsfors", horizon_h: 24, vars: ["pv", "load"] },
			stopped: true,
		});
	});
});

describe("openai-chat-wire hardening", () => {
	it("recognizes [DONE] and rejects malformed, truncated, and non-object chunks", () => {
		expect(parseOpenAIChatSseData("[DONE]")).toEqual({ kind: "done" });
		expect(parseOpenAIChatSseData("  [DONE]  ")).toEqual({ kind: "done" });

		const badInputs = ["", "{", "null", "true", "123", '"proxy-text"', "[]", '[{"choices":[]}]'];
		for (const input of badInputs) {
			expect(parseOpenAIChatChunkJson(input).ok).toBe(false);
			expect(parseOpenAIChatSseData(input).kind).toBe("invalid");
		}
		expect(parseOpenAIChatChunk(null).ok).toBe(false);
		expect(parseOpenAIChatChunk(undefined).ok).toBe(false);
		expect(parseOpenAIChatChunk([]).ok).toBe(false);
	});

	it("validates choice and tool_call indices strictly and rejects invalid delta/error shapes", () => {
		expect(parseOpenAIIndex(0)).toBe(0);
		expect(Object.is(parseOpenAIIndex(-0), 0)).toBe(true);
		expect(parseOpenAIIndex(3)).toBe(3);

		for (const bad of [-1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 2.5, "0", Number.MAX_SAFE_INTEGER + 1]) {
			expect(parseOpenAIIndex(bad)).toBeUndefined();
			expect(parseOpenAIChoice({ index: bad, delta: { content: "x" } }).ok).toBe(false);
			expect(parseOpenAIToolCallDelta({ index: bad, id: "c1" }).ok).toBe(false);
		}

		expect(parseOpenAIChatChunk({ choices: "not-array" }).ok).toBe(false);
		expect(parseOpenAIChatChunk({ usage: "not-object" }).ok).toBe(false);
		expect(parseOpenAIChoice({ index: 0, delta: "bad" }).ok).toBe(false);
		expect(parseOpenAIChoice({ index: 0, delta: { content: { nested: true } } }).ok).toBe(false);
		expect(parseOpenAIChoice({ index: 0, delta: { tool_calls: "bad" } }).ok).toBe(false);
		expect(parseOpenAIToolCallDelta({ index: 0, type: "invalid_type" }).ok).toBe(false);
		expect(parseOpenAIToolCallDelta({ index: 0, function: { arguments: 123 } }).ok).toBe(false);
		expect(parseOpenAIChunkError({ code: Number.NaN, message: "bad" }).ok).toBe(false);
		expect(parseOpenAIChunkError("string error")).toEqual({ ok: true, value: { message: "string error" } });
	});

	it("sanitizes OpenAI usage counters by dropping negative, non-finite, fractional, and wrong-type values", () => {
		expect(sanitizeOpenAIUsage(null)).toBeUndefined();
		expect(sanitizeOpenAIUsage([])).toBeUndefined();

		const clean = sanitizeOpenAIUsage({
			prompt_tokens: 140,
			completion_tokens: Number.NaN,
			total_tokens: -10,
			prompt_tokens_details: { cached_tokens: 100 },
			completion_tokens_details: { reasoning_tokens: Number.POSITIVE_INFINITY },
		});
		expect(clean).toEqual({
			prompt_tokens: 140,
			prompt_tokens_details: { cached_tokens: 100 },
		});

		const zero = sanitizeOpenAIUsage({
			prompt_tokens: -0,
			completion_tokens: 4.2,
			prompt_tokens_details: { cached_tokens: -5 },
		});
		expect(zero).toEqual({ prompt_tokens: 0 });
		expect(Object.is(zero?.prompt_tokens, 0)).toBe(true);
	});

	it("strips prototype-pollution keys from chunks and tool-call arguments without polluting Object.prototype", () => {
		const rawChunk =
			'{"id":"chat-1","__proto__":{"pollutedChunk":true},"constructor":{"prototype":{"evilChunk":true}},"choices":[{"index":0,"__proto__":{"c":1},"delta":{"content":"hi","__proto__":{"d":1}}}]}';
		const parsed = parseOpenAIChatChunkJson(rawChunk);
		expect(parsed.ok).toBe(true);
		if (parsed.ok) {
			expect(Object.hasOwn(parsed.value, "__proto__")).toBe(false);
			expect(Object.hasOwn(parsed.value, "constructor")).toBe(false);
			expect(parsed.value.choices?.[0]?.delta?.content).toBe("hi");
		}

		const pollutedArgs =
			'{"site":"SE3","__proto__":{"pollutedArg":true},"nested":{"constructor":{"x":1},"prototype":{"y":2},"items":[{"__proto__":{"z":3},"ok":true}]}}';
		const argRes = parseOpenAIToolArguments(pollutedArgs);
		expect(argRes.ok).toBe(true);
		if (argRes.ok) {
			expect(argRes.value).toEqual({ site: "SE3", nested: { items: [{ ok: true }] } });
			expect(Object.hasOwn(argRes.value, "__proto__")).toBe(false);
			expect(Object.hasOwn(argRes.value, "constructor")).toBe(false);
		}
		expect(({} as Record<string, unknown>).pollutedChunk).toBeUndefined();
		expect(({} as Record<string, unknown>).evilChunk).toBeUndefined();
		expect(({} as Record<string, unknown>).pollutedArg).toBeUndefined();

		const circular: Record<string, unknown> = { k: "v" };
		circular.loop = circular;
		expect(sanitizeOpenAIObject(circular)).toEqual({ k: "v" });
	});

	it("returns sentinel on truncated or non-object tool-call argument JSON", () => {
		expect(parseOpenAIToolArguments("")).toEqual({ ok: true, value: {} });

		const truncated = parseOpenAIToolArguments('{"site":"Bengt');
		expect(truncated.ok).toBe(false);
		if (!truncated.ok) {
			expect(truncated.sentinel.__rawJson).toBe('{"site":"Bengt');
			expect(truncated.sentinel.__parseError.length).toBeGreaterThan(0);
		}

		const arrayArgs = parseOpenAIToolArguments("[1, 2, 3]");
		expect(arrayArgs.ok).toBe(false);
		if (!arrayArgs.ok) {
			expect(arrayArgs.sentinel.__parseError).toBe("Tool call arguments must be a JSON object");
		}
	});

	it("accumulates parallel, out-of-order, reused-index, indexless, and truncated tool calls safely", () => {
		const acc = new OpenAIChatWireAccumulator();

		// Out-of-order tool call indices (2 before 0) + indexless continuation + reused index 0 with new id.
		expect(
			acc.apply({
				choices: [{ index: 0, delta: { tool_calls: [{ index: 2, id: "call_2", type: "function", function: { name: "fn_two", arguments: '{"b":' } }] } }],
			}).ok,
		).toBe(true);
		expect(
			acc.apply({
				choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: "call_0a", type: "function", function: { name: "fn_zero", arguments: '{"a":1}' } }] } }],
			}).ok,
		).toBe(true);
		expect(
			acc.apply({
				choices: [{ index: 0, delta: { tool_calls: [{ index: 2, function: { arguments: "2}" } }] } }],
			}).ok,
		).toBe(true);
		// Reused index 0 with a new id starts a distinct call; indexless continuation appends to newest call.
		expect(
			acc.apply({
				choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: "call_0b", type: "function", function: { name: "fn_broken", arguments: '{"cut":' } }] } }],
			}).ok,
		).toBe(true);
		expect(
			acc.apply({
				choices: [{ index: 0, delta: { tool_calls: [{ function: { arguments: '"val' } }] } }],
			}).ok,
		).toBe(true);

		// Invalid mid-stream frame does not corrupt accumulated state.
		expect(acc.applySseData("{not-json")).toEqual(expect.objectContaining({ kind: "invalid" }));

		// Usage across chunks + poisoned usage chunk afterwards does not corrupt counters.
		expect(acc.apply({ choices: [], usage: { prompt_tokens: 140, prompt_tokens_details: { cached_tokens: 100 } } }).ok).toBe(true);
		expect(acc.apply({ choices: [], usage: { completion_tokens: 20 } }).ok).toBe(true);
		expect(acc.apply({ choices: [], usage: { prompt_tokens: Number.NaN, completion_tokens: -5, prompt_tokens_details: { cached_tokens: Number.POSITIVE_INFINITY } } }).ok).toBe(true);
		expect(acc.usage).toEqual({ input: 40, output: 20, cacheRead: 100, reasoningTokens: 0, totalTokens: 160 });

		expect(acc.applySseData("[DONE]")).toEqual({ kind: "done" });
		expect(acc.sawDone).toBe(true);

		const calls = acc.finalizeToolCalls();
		expect(calls).toHaveLength(3);
		expect(calls[0]).toMatchObject({ id: "call_2", name: "fn_two", arguments: { b: 2 }, parseError: undefined });
		expect(calls[1]).toMatchObject({ id: "call_0a", name: "fn_zero", arguments: { a: 1 }, parseError: undefined });
		expect(calls[2]?.id).toBe("call_0b");
		expect(calls[2]?.parseError).toBeDefined();
		expect(calls[2]?.arguments).toMatchObject({ __rawJson: '{"cut":"val' });
	});

	it("replays real OpenAI SSE fixtures across tiny chunks accurately", async () => {
		const raw = await openaiFixture("parallel-tools.sse");
		const acc = new OpenAIChatWireAccumulator();
		for await (const sse of readServerSentEvents(chunkedBody(raw, 3))) {
			const res = acc.applySseData(sse.data);
			expect(res.kind).not.toBe("invalid");
		}
		expect(acc.sawDone).toBe(true);
		expect(acc.finishReason).toBe("tool_calls");
		expect(acc.usage).toEqual({ input: 210, output: 48, cacheRead: 0, reasoningTokens: 0, totalTokens: 258 });
		const calls = acc.finalizeToolCalls();
		expect(calls.map((c) => ({ id: c.id, name: c.name, arguments: c.arguments }))).toEqual([
			{ id: "call_fcst", name: "get_forecast", arguments: { site: "Bengtsfors", horizon_h: 24 } },
			{ id: "call_price", name: "get_prices", arguments: { zone: "SE3" } },
		]);
	});
});

describe("EventStream hardening", () => {
	it("preserves deterministic FIFO ordering across buffered items, waiting consumers, and queue compaction", async () => {
		const stream = new EventStream<number, number>(
			(n) => n === 199,
			(n) => n,
		);
		// Push > 64 items before iteration starts to exercise compaction.
		for (let i = 0; i < 100; i++) stream.push(i);

		const seen: number[] = [];
		const iter = stream[Symbol.asyncIterator]();

		// Drain first 100 buffered items.
		for (let i = 0; i < 100; i++) {
			const step = await iter.next();
			expect(step.done).toBe(false);
			seen.push(step.value);
		}
		expect(stream.queue.length).toBe(0);

		// Interleave waiting promises and pushes.
		const waitA = iter.next();
		const waitB = iter.next();
		stream.push(100);
		stream.push(101);
		expect(await waitA).toEqual({ value: 100, done: false });
		expect(await waitB).toEqual({ value: 101, done: false });
		seen.push(100, 101);

		for (let i = 102; i < 200; i++) stream.push(i);
		for await (const item of iter) {
			seen.push(item);
		}

		expect(seen).toEqual(Array.from({ length: 200 }, (_, i) => i));
		expect(await stream.result()).toBe(199);
	});

	it("delivers events deterministically in FIFO order across concurrent waiting consumers", async () => {
		const stream = new EventStream<string, string>(
			(s) => s === "end",
			(s) => s,
		);
		const c1 = stream[Symbol.asyncIterator]();
		const c2 = stream[Symbol.asyncIterator]();
		const c3 = stream[Symbol.asyncIterator]();

		const p1 = c1.next();
		const p2 = c2.next();
		const p3 = c3.next();

		stream.push("first");
		stream.push("second");
		stream.push("end");

		expect(await p1).toEqual({ value: "first", done: false });
		expect(await p2).toEqual({ value: "second", done: false });
		expect(await p3).toEqual({ value: "end", done: false });
		expect(await c1.next()).toEqual({ value: undefined, done: true });
		expect(await stream.result()).toBe("end");
	});

	it("enforces idempotent end(), fail(), abort(), and push-after-end safety", async () => {
		// Double end() keeps first result and ignores subsequent pushes/fails/aborts.
		const s1 = new EventStream<string, string>(
			() => false,
			(v) => v,
		);
		s1.push("a");
		s1.end("first-result");
		s1.end("second-result");
		s1.push("ignored");
		s1.fail(new Error("late failure must be ignored"));
		s1.abort("late abort must be ignored");

		const out1: string[] = [];
		for await (const item of s1) out1.push(item);
		expect(out1).toEqual(["a"]);
		expect(await s1.result()).toBe("first-result");
		expect(s1.failed).toBe(false);
		expect(s1.aborted).toBe(false);

		// fail() after normal completion never flips failed state or breaks draining.
		const s2 = new EventStream<string, string>(
			(v) => v === "done",
			(v) => v,
		);
		s2.push("before");
		s2.push("done");
		s2.fail(new Error("cleanup error after completion"));
		const out2: string[] = [];
		for await (const item of s2) out2.push(item);
		expect(out2).toEqual(["before", "done"]);
		expect(await s2.result()).toBe("done");
		expect(s2.failed).toBe(false);

		// Double fail() preserves original error.
		const s3 = new EventStream<string, string>(
			() => false,
			(v) => v,
		);
		const firstErr = new Error("first-boom");
		s3.fail(firstErr);
		s3.fail(new Error("second-boom"));
		s3.end("ignored");
		s3.push("ignored");
		await expect(s3.result()).rejects.toThrow("first-boom");
		const iter3 = s3[Symbol.asyncIterator]();
		await expect(iter3.next()).rejects.toThrow("first-boom");
		// Calling next() after terminal error returns done instead of throwing infinitely.
		expect(await iter3.next()).toEqual({ value: undefined, done: true });

		// end() with no result rejects result() cleanly while iteration finishes without throwing.
		const s4 = new EventStream<string, string>(
			() => false,
			(v) => v,
		);
		s4.push("only");
		s4.end();
		s4.end("too-late");
		const out4: string[] = [];
		for await (const item of s4) out4.push(item);
		expect(out4).toEqual(["only"]);
		await expect(s4.result()).rejects.toThrow("Stream ended without a final result");
	});

	it("handles abort() idempotently with default AbortError and custom reason", async () => {
		const s1 = new EventStream<string, string>(
			() => false,
			(v) => v,
		);
		const iter1 = s1[Symbol.asyncIterator]();
		const pending = iter1.next();

		s1.abort();
		s1.abort(new Error("ignored second abort"));
		s1.push("ignored");
		expect(s1.aborted).toBe(true);
		expect(s1.failed).toBe(true);

		let caught: unknown;
		try {
			await pending;
		} catch (err) {
			caught = err;
		}
		expect(caught).toBeInstanceOf(Error);
		expect((caught as Error).name).toBe("AbortError");
		await expect(s1.result()).rejects.toThrow("Stream aborted");

		const s2 = new EventStream<string, string>(
			() => false,
			(v) => v,
		);
		const customReason = new Error("caller cancelled");
		s2.abort(customReason);
		await expect(s2.result()).rejects.toBe(customReason);
	});

	it("cleans up pending waiters on early for-await break, return(), and throw() with zero unhandled rejections", async () => {
		const unhandled: unknown[] = [];
		const onUnhandled = (reason: unknown) => {
			unhandled.push(reason);
		};
		process.on("unhandledRejection", onUnhandled);
		try {
			// Early break from for-await followed by producer fail().
			const s1 = new EventStream<number, number>(
				() => false,
				(v) => v,
			);
			s1.push(1);
			s1.push(2);
			const received: number[] = [];
			for await (const n of s1) {
				received.push(n);
				if (n === 1) break;
			}
			expect(received).toEqual([1]);
			expect(s1.waiting).toHaveLength(0);
			s1.fail(new Error("late failure after early break"));

			// Calling return() while next() is awaiting resolves immediately and detaches waiter.
			const s2 = new EventStream<number, number>(
				() => false,
				(v) => v,
			);
			const iter2 = s2[Symbol.asyncIterator]();
			const waitingNext = iter2.next();
			expect(s2.waiting).toHaveLength(1);
			const ret = await iter2.return();
			expect(ret).toEqual({ value: undefined, done: true });
			expect(await waitingNext).toEqual({ value: undefined, done: true });
			expect(s2.waiting).toHaveLength(0);
			s2.fail(new Error("failure after return()"));

			// Calling throw() while next() is awaiting detaches waiter and rejects cleanly.
			const s3 = new EventStream<number, number>(
				() => false,
				(v) => v,
			);
			const iter3 = s3[Symbol.asyncIterator]();
			const waitingNext3 = iter3.next();
			expect(s3.waiting).toHaveLength(1);
			await expect(iter3.throw(new Error("consumer-abort"))).rejects.toThrow("consumer-abort");
			expect(await waitingNext3).toEqual({ value: undefined, done: true });
			expect(s3.waiting).toHaveLength(0);
			s3.abort();

			// Allow microtask queue to flush to verify zero unhandled rejections.
			await new Promise((resolve) => setTimeout(resolve, 0));
			expect(unhandled).toEqual([]);
		} finally {
			process.off("unhandledRejection", onUnhandled);
		}
	});

	it("fails cleanly if isComplete or extractResult throws inside push() instead of hanging", async () => {
		const s1 = new EventStream<{ done: boolean }, string>(
			(e) => e.done,
			() => {
				throw new Error("extract boom");
			},
		);
		const iter1 = s1[Symbol.asyncIterator]();
		const pending = iter1.next();
		s1.push({ done: true });
		await expect(pending).rejects.toThrow("extract boom");
		await expect(s1.result()).rejects.toThrow("extract boom");
		expect(s1.failed).toBe(true);

		// Re-entrant end() inside isComplete must not corrupt settled result.
		const s2 = new EventStream<string, string>(
			(v) => {
				if (v === "trigger") s2.end("reentrant");
				return false;
			},
			(v) => v,
		);
		s2.push("trigger");
		expect(await s2.result()).toBe("reentrant");
	});

	it("preserves undefined event values and hardens AssistantMessageEventStreamImpl", async () => {
		const undefStream = new EventStream<number | undefined, string>(
			() => false,
			() => "done",
		);
		undefStream.push(undefined);
		undefStream.push(42);
		undefStream.end("ok");
		const values: Array<number | undefined> = [];
		for await (const v of undefStream) values.push(v);
		expect(values).toEqual([undefined, 42]);
		expect(await undefStream.result()).toBe("ok");

		// AssistantMessageEventStreamImpl resolves on both done and error events.
		const okMsg = makeAssistantMessage("stop");
		const okStream = new AssistantMessageEventStreamImpl();
		okStream.push({ type: "start", partial: okMsg });
		okStream.push({ type: "done", reason: "stop", message: okMsg });
		okStream.end();
		expect(await okStream.result()).toBe(okMsg);

		const errMsg = makeAssistantMessage("error");
		const errStream = new AssistantMessageEventStreamImpl();
		errStream.push({ type: "error", reason: "error", error: errMsg });
		expect(await errStream.result()).toBe(errMsg);
	});
});
