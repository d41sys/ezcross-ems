import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import {
	type AssistantMessageEvent,
	buildAnthropicParams,
	emptyUsage,
	type Context,
	getModel,
	type Model,
	mapStopReason,
	streamAnthropic,
	streamSimpleAnthropic,
} from "../src/index.ts";
import { chunkedBody, fakeFetch, fixture, jsonError, sseResponse } from "./helpers.ts";

const sonnet = getModel("anthropic", "claude-sonnet-4-5") as Model;
const ask: Context = { systemPrompt: ["You are an EMS operator."], messages: [user("Status?")] };

function user(text: string) {
	return { role: "user" as const, content: text, timestamp: 1 };
}

async function drain(source: AsyncIterable<AssistantMessageEvent>) {
	const seen: AssistantMessageEvent[] = [];
	for await (const item of source) seen.push(item);
	return seen;
}

async function runFixture(name: string, context: Context = ask) {
	const body = await fixture(name);
	const { fetchFn, requests } = fakeFetch([(init) => sseResponse(body, init.signal)]);
	const stream = streamAnthropic(sonnet, context, { apiKey: "sk-test", fetch: fetchFn });
	const events = await drain(stream);
	return { events, message: await stream.result(), requests };
}

describe("anthropic-messages SSE parsing", () => {
	it("streams plain text with usage, cache tokens and cost", async () => {
		const { events, message, requests } = await runFixture("text.sse");
		expect(events.map((e) => e.type)).toEqual([
			"start",
			"text_start",
			"text_delta",
			"text_delta",
			"text_delta",
			"text_end",
			"done",
		]);
		expect(message.content).toEqual([{ type: "text", text: "Hello! The grid is stable." }]);
		expect(message.stopReason).toBe("stop");
		expect(message.usage).toMatchObject({ input: 25, output: 12, cacheRead: 100, cacheWrite: 50, totalTokens: 187 });
		const expected = (25 * 3 + 12 * 15 + 100 * 0.3 + 50 * 3.75) / 1_000_000;
		expect(message.usage.cost.total).toBeCloseTo(expected, 12);
		expect(requests[0]!.url).toBe("https://api.anthropic.com/v1/messages");
		expect(requests[0]!.headers).toMatchObject({ "x-api-key": "sk-test", "anthropic-version": "2023-06-01" });
		expect(requests[0]!.body.stream).toBe(true);
		expect(message.ttft).toBeGreaterThanOrEqual(0);
	});

	it("keeps thinking (with signature) separate from text", async () => {
		const { events, message } = await runFixture("thinking-text.sse");
		expect(events.filter((e) => e.type === "thinking_delta")).toHaveLength(2);
		expect(message.content).toEqual([
			{
				type: "thinking",
				thinking: "PV peaks at noon, so charge then.",
				thinkingSignature: "EqQBCgIYAhIM1gbcDa9GJwZA2b3h",
			},
			{ type: "text", text: "Charge the battery between 11:00 and 14:00." },
		]);
	});

	it("accumulates chunked input_json_delta into tool-call arguments", async () => {
		const { events, message } = await runFixture("tool-use.sse");
		expect(message.stopReason).toEqual("toolUse");
		const deltas = events.filter((e) => e.type === "toolcall_delta");
		expect(deltas).toHaveLength(6);
		const end = events.find((e) => e.type === "toolcall_end");
		const args = { site: "Bengtsfors", horizon_h: 24, vars: ["pv", "load"] };
		expect(end?.type === "toolcall_end" && end.toolCall).toEqual({
			type: "toolCall",
			id: "toolu_01A09q90qw90lq917835lq9",
			name: "get_forecast",
			arguments: args,
		});
		expect(message.content[1]).toEqual({
			type: "toolCall",
			id: "toolu_01A09q90qw90lq917835lq9",
			name: "get_forecast",
			arguments: args,
		});
	});

	it("exposes partial arguments while JSON is still streaming", async () => {
		const body = await fixture("tool-use.sse");
		const { fetchFn } = fakeFetch([() => sseResponse(body)]);
		const snapshots: string[] = [];
		// `partial` is the live message, so snapshot it as each delta arrives.
		for await (const e of streamAnthropic(sonnet, ask, { apiKey: "k", fetch: fetchFn })) {
			const part = e.type === "toolcall_delta" ? e.partial.content[1] : undefined;
			if (part?.type === "toolCall") snapshots.push(JSON.stringify(part.arguments));
		}
		expect(snapshots).toContain(JSON.stringify({ site: "Bengtsfors" }));
		expect(snapshots).toContain(JSON.stringify({ site: "Bengtsfors", horizon_h: 2 }));
	});

	it("maps max_tokens to stopReason length", async () => {
		const { events, message } = await runFixture("max-tokens.sse");
		expect(message.stopReason).toBe("length");
		expect(events.at(-1)).toMatchObject({ type: "done", reason: "length" });
	});

	it("reports refusal as an error message, not a throw", async () => {
		const { message } = await runFixture("refusal.sse");
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toContain("refusal");
	});

	it("turns a mid-stream error event into stopReason error, keeping partial text", async () => {
		const { events, message } = await runFixture("mid-stream-error.sse");
		expect(events.at(-1)?.type).toEqual("error");
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toBe("overloaded_error: Overloaded");
		expect(message.content).toEqual([{ type: "text", text: "Partial " }]);
	});

	it("maps documented stop reasons like omp", () => {
		expect(mapStopReason("end_turn")).toBe("stop");
		expect(mapStopReason("stop_sequence")).toBe("stop");
		expect(mapStopReason("pause_turn")).toBe("stop");
		expect(mapStopReason("model_context_window_exceeded")).toBe("length");
		expect(mapStopReason("refusal")).toBe("error");
		expect(mapStopReason("something_new")).toBe("stop");
	});
});

describe("anthropic-messages HTTP errors and retries", () => {
	it("returns 401 as an error message without retrying", async () => {
		const { fetchFn, requests } = fakeFetch([() => jsonError(401, "authentication_error", "invalid x-api-key")]);
		const message = await streamAnthropic(sonnet, ask, { apiKey: "bad", fetch: fetchFn }).result();
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toBe("401 authentication_error: invalid x-api-key");
		expect(requests).toHaveLength(1);
	});

	it("retries 429 and 529 before succeeding", async () => {
		const body = await fixture("text.sse");
		const { fetchFn, requests } = fakeFetch([
			() => jsonError(429, "rate_limit_error", "slow down", { "retry-after": "0" }),
			() => jsonError(529, "overloaded_error", "Overloaded"),
			() => sseResponse(body),
		]);
		const message = await streamAnthropic(sonnet, ask, { apiKey: "k", fetch: fetchFn, maxRetryDelayMs: 0 }).result();
		expect(message.stopReason).toBe("stop");
		expect(requests).toHaveLength(3);
	});

	it("gives up on 429 after maxRetries", async () => {
		const reply = () => jsonError(429, "rate_limit_error", "slow down");
		const { fetchFn, requests } = fakeFetch([reply, reply]);
		const message = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: fetchFn,
			maxRetries: 1,
			maxRetryDelayMs: 0,
		}).result();
		expect(message).toMatchObject({ stopReason: "error", errorMessage: "429 rate_limit_error: slow down" });
		expect(requests).toHaveLength(2);
	});

	it("retries an overloaded error event that arrives before any content", async () => {
		const first = await fixture("overloaded-before-content.sse");
		const second = await fixture("text.sse");
		const { fetchFn, requests } = fakeFetch([() => sseResponse(first), () => sseResponse(second)]);
		const message = await streamAnthropic(sonnet, ask, { apiKey: "k", fetch: fetchFn, maxRetryDelayMs: 0 }).result();
		expect(message.stopReason).toBe("stop");
		expect(requests).toHaveLength(2);
	});

	it("reports a missing key as an error message", async () => {
		const message = await streamAnthropic(sonnet, ask, {}).result();
		expect(message).toMatchObject({ stopReason: "error", errorMessage: 'No API key for provider "anthropic"' });
	});

	it("never throws when fetch itself rejects", async () => {
		const { fetchFn } = fakeFetch([
			() => {
				throw new TypeError("network down");
			},
		]);
		const message = await streamAnthropic(sonnet, ask, { apiKey: "k", fetch: fetchFn, maxRetries: 0 }).result();
		expect(message).toMatchObject({ stopReason: "error", errorMessage: "network down" });
	});
});

describe("anthropic-messages abort", () => {
	it("ends with stopReason aborted when the signal fires mid-stream", async () => {
		const full = await fixture("text.sse");
		const head = full.slice(0, full.indexOf("event: content_block_delta", full.indexOf("Hello")));
		const abort = new AbortController();
		const { fetchFn } = fakeFetch([
			(init) => {
				const encoded = new TextEncoder().encode(head);
				const stalled = new ReadableStream<Uint8Array>({
					start(stream) {
						stream.enqueue(encoded);
						init.signal?.addEventListener("abort", () => stream.error(init.signal?.reason));
					},
				});
				return new Response(stalled, { status: 200 });
			},
		]);
		const stream = streamAnthropic(sonnet, ask, { apiKey: "k", fetch: fetchFn, signal: abort.signal });
		const events: AssistantMessageEvent[] = [];
		for await (const ev of stream) {
			events.push(ev);
			if (ev.type === "text_delta") abort.abort();
		}
		const message = await stream.result();
		expect(message.stopReason).toBe("aborted");
		expect(message.content).toEqual([{ type: "text", text: "Hello" }]);
		expect(events.at(-1)).toMatchObject({ type: "error", reason: "aborted" });
	});

	it("aborts while waiting for a retry backoff", async () => {
		const abort = new AbortController();
		const { fetchFn } = fakeFetch([
			() => {
				queueMicrotask(() => abort.abort());
				return jsonError(529, "overloaded_error", "Overloaded", { "retry-after": "30" });
			},
		]);
		const message = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: fetchFn,
			signal: abort.signal,
		}).result();
		expect(message.stopReason).toBe("aborted");
	});
});

describe("anthropic-messages request conversion", () => {
	const context: Context = {
		systemPrompt: ["You are an EMS operator.", "Site: Bengtsfors."],
		tools: [
			{
				name: "get_forecast",
				description: "PV/load forecast",
				parameters: Type.Object({ site: Type.String(), horizon_h: Type.Integer({ minimum: 1 }) }),
			},
		],
		messages: [
			{
				role: "user",
				content: [
					{ type: "text", text: "What does this plot show?" },
					{ type: "image", data: "R0lGODlhAQAB", mimeType: "image/png" },
				],
				timestamp: 1,
			},
			{
				role: "assistant",
				content: [
					{ type: "thinking", thinking: "Need the forecast.", thinkingSignature: "sig-1" },
					{ type: "thinking", thinking: "unsigned note" },
					{ type: "redactedThinking", data: "opaque" },
					{ type: "text", text: "" },
					{ type: "toolCall", id: "t1", name: "get_forecast", arguments: { site: "B", horizon_h: 24 } },
					{ type: "toolCall", id: "t2", name: "get_forecast", arguments: { site: "C", horizon_h: 6 } },
				],
				api: "anthropic-messages",
				provider: "anthropic",
				model: "claude-sonnet-4-5",
				usage: emptyUsage(),
				stopReason: "toolUse",
				timestamp: 2,
			},
			{
				role: "toolResult",
				toolCallId: "t1",
				toolName: "get_forecast",
				content: [{ type: "text", text: "pv: 3.2 kW" }],
				isError: false,
				timestamp: 3,
			},
			{
				role: "toolResult",
				toolCallId: "t2",
				toolName: "get_forecast",
				content: [],
				isError: true,
				timestamp: 4,
			},
		],
	};

	it("builds system, messages, tool results and tool schemas", () => {
		const params = buildAnthropicParams(sonnet, context);
		expect(params.system).toEqual([
			{ type: "text", text: "You are an EMS operator." },
			{ type: "text", text: "Site: Bengtsfors.", cache_control: { type: "ephemeral" } },
		]);
		expect(params.max_tokens).toBe(64_000);
		expect(params.messages).toEqual([
			{
				role: "user",
				content: [
					{ type: "text", text: "What does this plot show?" },
					{ type: "image", source: { type: "base64", media_type: "image/png", data: "R0lGODlhAQAB" } },
				],
			},
			{
				role: "assistant",
				content: [
					{ type: "thinking", thinking: "Need the forecast.", signature: "sig-1" },
					{ type: "text", text: "unsigned note" },
					{ type: "redacted_thinking", data: "opaque" },
					{ type: "tool_use", id: "t1", name: "get_forecast", input: { site: "B", horizon_h: 24 } },
					{ type: "tool_use", id: "t2", name: "get_forecast", input: { site: "C", horizon_h: 6 } },
				],
			},
			{
				role: "user",
				content: [
					{ type: "tool_result", tool_use_id: "t1", content: [{ type: "text", text: "pv: 3.2 kW" }] },
					{
						type: "tool_result",
						tool_use_id: "t2",
						content: [{ type: "text", text: "(no output)" }],
						is_error: true,
						cache_control: { type: "ephemeral" },
					},
				],
			},
		]);
		expect(params.tools).toEqual([
			{
				name: "get_forecast",
				description: "PV/load forecast",
				input_schema: {
					type: "object",
					properties: { site: { type: "string" }, horizon_h: { type: "integer", minimum: 1 } },
					required: ["site", "horizon_h"],
				},
			},
		]);
	});

	it("skips failed assistant turns and empty user text", () => {
		const params = buildAnthropicParams(sonnet, {
			messages: [
				user("first"),
				{ ...(context.messages[1] as object), stopReason: "error" } as Context["messages"][number],
				user("   "),
				user("second"),
			],
		});
		expect(params.messages.map((m) => m.role)).toEqual(["user", "user"]);
		expect(params.system).toBeUndefined();
	});

	it("enables thinking from reasoning effort and drops temperature", async () => {
		const body = await fixture("text.sse");
		const { fetchFn, requests } = fakeFetch([() => sseResponse(body)]);
		await streamSimpleAnthropic(sonnet, context, {
			apiKey: "k",
			fetch: fetchFn,
			reasoning: "high",
			temperature: 0.2,
			maxTokens: 1000,
		}).result();
		const sent = requests[0]!;
		expect(sent.body.thinking).toEqual({ type: "enabled", budget_tokens: 16384 });
		expect(sent.body.max_tokens).toBe(16384 + 4000);
		expect(sent.body.temperature).toBeUndefined();
		expect(sent.headers["anthropic-beta"]).toBe("interleaved-thinking-2025-05-14");
	});
});

describe("SSE chunking", () => {
	it("parses identically for 1-byte chunks", async () => {
		const body = await fixture("tool-use.sse");
		const { fetchFn } = fakeFetch([() => new Response(chunkedBody(body, 1), { status: 200 })]);
		const message = await streamAnthropic(sonnet, ask, { apiKey: "k", fetch: fetchFn }).result();
		expect(message.content[1]).toMatchObject({ arguments: { site: "Bengtsfors", horizon_h: 24 } });
	});
});
