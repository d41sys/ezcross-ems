import { afterEach, describe, expect, it } from "bun:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Type } from "@sinclair/typebox";
import {
	type AssistantMessage,
	type AssistantMessageEvent,
	AuthStorage,
	buildOpenAIChatParams,
	type Context,
	convertOpenAIMessages,
	createLocalModel,
	getModel,
	type Model,
	setAuthStorage,
	stream,
	streamOpenAIChat,
	streamSimpleOpenAIChat,
	validateToolArguments,
} from "../src/index.ts";
import {
	errorReply,
	type FakeOpenAIServer,
	openaiFixture,
	type OpenAIServerOptions,
	type Reply,
	sseReply,
	stallingReply,
	startOpenAIServer,
} from "./openai-server.ts";

const gpt = getModel("openai", "gpt-4.1") as Model;
const reasoner = getModel("openai", "gpt-5-mini") as Model;
const ask: Context = { systemPrompt: ["You are an EMS operator."], messages: [user("Battery status?")] };

function user(text: string) {
	return { role: "user" as const, content: text, timestamp: 1 };
}

async function drain(source: AsyncIterable<AssistantMessageEvent>) {
	const seen: AssistantMessageEvent[] = [];
	for await (const item of source) seen.push(item);
	return seen;
}

let servers: FakeOpenAIServer[] = [];

function serve(options: OpenAIServerOptions) {
	const server = startOpenAIServer(options);
	servers.push(server);
	return server;
}

/** The catalog model re-pointed at a loopback server. */
function against(model: Model, baseUrl: string): Model {
	return { ...model, baseUrl };
}

afterEach(() => {
	for (const server of servers) server.stop();
	servers = [];
	setAuthStorage(undefined);
});

async function runAgainst(replies: Reply[], context = ask) {
	const server = serve({ replies });
	const s = streamOpenAIChat(against(gpt, server.baseUrl), context, { apiKey: "sk-test", maxRetryDelayMs: 0 });
	const events = await drain(s);
	return { server, events, message: await s.result() };
}

describe("openai-chat streaming", () => {
	it("streams text, splits cached prompt tokens out of input, and prices usage", async () => {
		const { server, events, message } = await runAgainst([sseReply(await openaiFixture("text.sse"))]);
		expect(events.map((e) => e.type)).toEqual(["start", "text_start", "text_delta", "text_delta", "text_delta", "text_end", "done"]);
		expect(message.content).toEqual([{ type: "text", text: "Battery is at 64%, charging." }]);
		expect(message.stopReason).toBe("stop");
		// prompt_tokens 140 includes 100 cached ones.
		expect(message.usage).toMatchObject({ input: 40, output: 9, cacheRead: 100, totalTokens: 149 });
		expect(message.usage.cost.total).toBeCloseTo((40 * 2 + 9 * 8 + 100 * 0.5) / 1_000_000, 12);
		expect(message.ttft).toBeGreaterThanOrEqual(0);

		const [request] = server.chatRequests();
		expect(request!.path).toBe("/v1/chat/completions");
		expect(request!.headers.authorization).toBe("Bearer sk-test");
		expect(request!.body).toMatchObject({
			model: "gpt-4.1",
			stream: true,
			stream_options: { include_usage: true },
			max_completion_tokens: 32_768,
		});
		expect(request!.body.max_tokens).toBeUndefined();
	});

	it("assembles interleaved parallel tool calls by index", async () => {
		const { events, message } = await runAgainst([sseReply(await openaiFixture("parallel-tools.sse"))]);
		expect(message.stopReason).toBe("toolUse");
		expect(message.content).toEqual([
			{ type: "toolCall", id: "call_fcst", name: "get_forecast", arguments: { site: "Bengtsfors", horizon_h: 24 } },
			{ type: "toolCall", id: "call_price", name: "get_prices", arguments: { zone: "SE3" } },
		]);
		expect(events.filter((e) => e.type === "toolcall_start")).toHaveLength(2);
		expect(events.filter((e) => e.type === "toolcall_delta").map((e) => e.type === "toolcall_delta" && e.delta)).toEqual([
			'{"site":"Bengt',
			'{"zone":',
			'sfors","horizon_h":',
			'"SE3"}',
			"24}",
		]);
		// Both calls end only after the finish chunk, in content order, without the private accumulator.
		const ends = events.filter((e) => e.type === "toolcall_end");
		expect(ends.map((e) => e.type === "toolcall_end" && e.contentIndex)).toEqual([0, 1]);
		expect(JSON.stringify(message)).not.toContain("partialJson");
		expect(message.usage).toMatchObject({ input: 210, output: 48, cacheRead: 0 });
	});

	it("keeps calls apart when a server reuses index 0 with new ids", async () => {
		const { message } = await runAgainst([sseReply(await openaiFixture("same-index-calls.sse"))]);
		expect(message.content).toEqual([
			{ type: "toolCall", id: "call_a1", name: "get_forecast", arguments: { site: "A" } },
			{ type: "toolCall", id: "call_b2", name: "get_forecast", arguments: { site: "B" } },
		]);
		// finish_reason "stop" alongside structured calls still means the agent must run them.
		expect(message.stopReason).toBe("toolUse");
	});

	it("reports unparseable argument JSON through the validation sentinel", async () => {
		const { message } = await runAgainst([sseReply(await openaiFixture("truncated-args.sse"))]);
		const call = message.content[0];
		if (call?.type !== "toolCall") throw new Error("expected a tool call");
		const tool = { name: "get_forecast", description: "d", parameters: Type.Object({ site: Type.String() }) };
		expect(() => validateToolArguments(tool, call)).toThrow(/not valid JSON[\s\S]*"site": "Beng/);
	});

	it("separates reasoning_content from the answer", async () => {
		const { events, message } = await runAgainst([sseReply(await openaiFixture("reasoning-text.sse"))]);
		expect(message.content).toEqual([
			{ type: "thinking", thinking: "Noon has the most PV, so schedule charging then." },
			{ type: "text", text: "Charge between 11:00 and 14:00." },
		]);
		expect(events.map((e) => e.type)).toContain("thinking_end");
	});

	const finishCases: Array<[string, string, string | undefined]> = [
		["length", "length", undefined],
		["content_filter", "error", "content_filter"],
	];
	for (const [finish, expected, errorText] of finishCases) {
		it(`maps finish_reason ${finish} to ${expected}`, async () => {
			const body =
				`data: {"choices":[{"index":0,"delta":{"content":"partial"},"finish_reason":null}]}\n\n` +
				`data: {"choices":[{"index":0,"delta":{},"finish_reason":"${finish}"}]}\n\ndata: [DONE]\n\n`;
			const { events, message } = await runAgainst([sseReply(body)]);
			expect(message.stopReason).toBe(expected as AssistantMessage["stopReason"]);
			if (errorText) {
				expect(events.at(-1)?.type).toBe("error");
				expect(message.errorMessage).toContain(errorText);
				expect(message.content).toEqual([{ type: "text", text: "partial" }]);
			} else {
				expect(events.at(-1)).toMatchObject({ type: "done", reason: "length" });
			}
		});
	}
});

describe("openai-chat failure handling", () => {
	it("ends in aborted when the caller aborts mid-stream and keeps the partial text", async () => {
		const head = `data: {"choices":[{"index":0,"delta":{"content":"Battery "},"finish_reason":null}]}\n\n`;
		const stalled = stallingReply(head);
		const server = serve({ replies: [stalled.reply] });
		const controller = new AbortController();
		const s = streamOpenAIChat(against(gpt, server.baseUrl), ask, { apiKey: "k", signal: controller.signal });
		const seen: string[] = [];
		for await (const event of s) {
			seen.push(event.type);
			if (event.type === "text_delta") controller.abort();
		}
		const message = await s.result();
		expect(seen.at(-1)).toBe("error");
		expect(message).toMatchObject({ stopReason: "aborted", errorMessage: "Request was aborted" });
		expect(message.content).toEqual([{ type: "text", text: "Battery " }]);
		// The adapter must release the socket instead of leaving the stalled response open.
		await stalled.disconnected;
	});

	it("honours an abort that fires during retry backoff", async () => {
		const server = serve({ replies: [errorReply(429, "slow down", { "retry-after": "30" }), sseReply("data: [DONE]\n\n")] });
		const controller = new AbortController();
		// Abort right after the 429 arrives, i.e. while the adapter sleeps before the retry.
		const abortAfterResponse = async (url: string, init: RequestInit) => {
			const response = await fetch(url, init);
			controller.abort();
			return response;
		};
		const s = streamOpenAIChat(against(gpt, server.baseUrl), ask, {
			apiKey: "k",
			signal: controller.signal,
			fetch: abortAfterResponse,
		});
		const message = await s.result();
		expect(message.stopReason).toBe("aborted");
		expect(server.chatRequests()).toHaveLength(1);
	});

	it("retries 429 (honouring retry-after-ms) and then succeeds", async () => {
		const text = await openaiFixture("text.sse");
		const server = serve({ replies: [errorReply(429, "rate limited", { "retry-after-ms": "1" }), sseReply(text)] });
		const message = await streamOpenAIChat(against(gpt, server.baseUrl), ask, { apiKey: "k" }).result();
		expect(message.stopReason).toBe("stop");
		expect(server.chatRequests()).toHaveLength(2);
		expect(message.usage.output).toBe(9);
	});

	it("returns the server's error text after retries are exhausted", async () => {
		const server = serve({ replies: [errorReply(500, "upstream exploded"), errorReply(500, "upstream exploded")] });
		const s = streamOpenAIChat(against(gpt, server.baseUrl), ask, { apiKey: "k", maxRetries: 1, maxRetryDelayMs: 0 });
		const events = await drain(s);
		const message = await s.result();
		expect(events.map((e) => e.type)).toEqual(["start", "error"]);
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toBe("500 server_error: upstream exploded");
		expect(server.chatRequests()).toHaveLength(2);
	});

	it("does not retry client errors", async () => {
		const server = serve({ replies: [errorReply(400, "unknown parameter"), sseReply("data: [DONE]\n\n")] });
		const message = await streamOpenAIChat(against(gpt, server.baseUrl), ask, { apiKey: "k", maxRetryDelayMs: 0 }).result();
		expect(message.errorMessage).toContain("400");
		expect(server.chatRequests()).toHaveLength(1);
	});

	it("fails on a malformed SSE line without dropping what streamed before it", async () => {
		const body =
			`data: {"choices":[{"index":0,"delta":{"content":"Grid "},"finish_reason":null}]}\n\n` +
			`data: {"choices":[{"index":0,"delta":{"content":"ok"\n\n`;
		const { message } = await runAgainst([sseReply(body)]);
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toContain("Malformed SSE chunk");
		expect(message.content).toEqual([{ type: "text", text: "Grid " }]);
	});

	it("treats a cut-off final frame as a truncated tail, not corruption", async () => {
		const complete =
			`data: {"choices":[{"index":0,"delta":{"content":"Done."},"finish_reason":"stop"}]}\n\n` +
			`data: {"choices":[],"usage":{"prompt_tok`;
		const { message } = await runAgainst([sseReply(complete)]);
		expect(message).toMatchObject({ stopReason: "stop", content: [{ type: "text", text: "Done." }] });

		// Without a finish_reason the truncation still fails the turn.
		const unfinished = `data: {"choices":[{"index":0,"delta":{"content":"Part"}}]}\n\ndata: {"choices":[{"ind`;
		const cut = await runAgainst([sseReply(unfinished)]);
		expect(cut.message.stopReason).toBe("error");
		expect(cut.message.errorMessage).toContain("ended before a finish_reason");
	});

	it("skips JSON scalar frames and retries a plain-text throttle that arrives before content", async () => {
		const text = await openaiFixture("text.sse");
		const throttled = `data: null\n\ndata: "429 proxy page"\n\ndata: 429 Too Many Requests\n\n`;
		const server = serve({ replies: [sseReply(throttled), sseReply(text)] });
		const message = await streamOpenAIChat(against(gpt, server.baseUrl), ask, { apiKey: "k", maxRetryDelayMs: 0 }).result();
		expect(message.stopReason).toBe("stop");
		expect(server.chatRequests()).toHaveLength(2);

		// Unrecognisable non-JSON text stays a loud failure.
		const junk = await runAgainst([sseReply(`data: <html>oops</html>\n\n`)]);
		expect(junk.message.errorMessage).toContain("Malformed SSE chunk");
	});

	it("flags a stream that closes before any finish_reason", async () => {
		const body = `data: {"choices":[{"index":0,"delta":{"content":"cut"},"finish_reason":null}]}\n\n`;
		const { message } = await runAgainst([sseReply(body)]);
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toContain("ended before a finish_reason");
	});

	it("accepts [DONE] without a finish_reason as a normal stop", async () => {
		const body = `data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n`;
		const { message } = await runAgainst([sseReply(body)]);
		expect(message).toMatchObject({ stopReason: "stop", content: [{ type: "text", text: "hi" }] });
	});

	it("retries an in-band rate-limit error only before content has streamed", async () => {
		const limited = `data: {"error":{"message":"busy","type":"rate_limit_exceeded"}}\n\n`;
		const text = await openaiFixture("text.sse");
		const early = serve({ replies: [sseReply(limited), sseReply(text)] });
		const recovered = await streamOpenAIChat(against(gpt, early.baseUrl), ask, { apiKey: "k", maxRetryDelayMs: 0 }).result();
		expect(recovered.stopReason).toBe("stop");

		const lateBody = `data: {"choices":[{"index":0,"delta":{"content":"Part"}}]}\n\n${limited}`;
		const late = serve({ replies: [sseReply(lateBody), sseReply(text)] });
		const failed = await streamOpenAIChat(against(gpt, late.baseUrl), ask, { apiKey: "k", maxRetryDelayMs: 0 }).result();
		expect(failed.stopReason).toBe("error");
		expect(failed.errorMessage).toBe("rate_limit_exceeded: busy");
		expect(late.chatRequests()).toHaveLength(1);
	});

	it("names the connection target when the server is down", async () => {
		const dead = serve({});
		const baseUrl = dead.baseUrl;
		dead.stop();
		const message = await streamOpenAIChat(against(gpt, baseUrl), ask, { apiKey: "k" }).result();
		expect(message.stopReason).toBe("error");
		expect(message.errorMessage).toContain(`Request to ${baseUrl} failed`);
	});
});

describe("provider credentials", () => {
	it("answers a missing OpenAI key with an error event naming the env var, without calling the server", async () => {
		const home = mkdtempSync(join(tmpdir(), "ezc-ai-openai-"));
		try {
			setAuthStorage(new AuthStorage({ home, platform: "linux", env: {} }));
			const server = serve({ replies: [sseReply("data: [DONE]\n\n")] });
			const s = stream(against(gpt, server.baseUrl), ask);
			const events = await drain(s);
			const message = await s.result();
			expect(events.map((e) => e.type)).toEqual(["start", "error"]);
			expect(message.stopReason).toBe("error");
			expect(message.errorMessage).toContain("OPENAI_API_KEY");
			expect(message.errorMessage).toContain("ezc login openai");
			expect(server.requests).toHaveLength(0);
		} finally {
			rmSync(home, { recursive: true, force: true });
		}
	});

	it("resolves the OpenAI key from OPENAI_API_KEY and sends it as a bearer token", async () => {
		const home = mkdtempSync(join(tmpdir(), "ezc-ai-openai-"));
		try {
			setAuthStorage(new AuthStorage({ home, platform: "linux", env: { OPENAI_API_KEY: "sk-env" } }));
			const server = serve({ replies: [sseReply(await openaiFixture("text.sse"))] });
			const message = await stream(against(gpt, server.baseUrl), ask).result();
			expect(message.stopReason).toBe("stop");
			expect(server.chatRequests()[0]!.headers.authorization).toBe("Bearer sk-env");
		} finally {
			rmSync(home, { recursive: true, force: true });
		}
	});

	it("runs local models with no key and no auth lookup, using max_tokens", async () => {
		// An auth store that would throw if consulted proves the keyless path never touches it.
		setAuthStorage({
			getApiKey: () => {
				throw new Error("auth store must not be consulted for local");
			},
		} as unknown as AuthStorage);
		const server = serve({ replies: [sseReply(await openaiFixture("text.sse"))] });
		const local = createLocalModel("qwen3:8b", server.baseUrl);
		const message = await stream(local, ask).result();
		expect(message.stopReason).toBe("stop");
		expect(message.provider).toBe("local");
		const [request] = server.chatRequests();
		expect(request!.headers.authorization).toBeUndefined();
		expect(request!.body).toMatchObject({ model: "qwen3:8b", max_tokens: 8192 });
		expect(request!.body.max_completion_tokens).toBeUndefined();
		expect(request!.body.store).toBeUndefined();
		// Cost stays zero for self-hosted models.
		expect(message.usage.cost.total).toBe(0);
	});
});

describe("request building", () => {
	const lookup = {
		name: "get_forecast",
		description: "Forecast a site",
		parameters: Type.Object({ site: Type.String() }),
		strict: true,
	};

	it("sends hosted-only fields to OpenAI but not to local servers", () => {
		const hosted = buildOpenAIChatParams(gpt, { ...ask, tools: [lookup] }, { temperature: 0.2 });
		expect(hosted.tools?.[0]).toEqual({
			type: "function",
			function: {
				name: "get_forecast",
				description: "Forecast a site",
				parameters: { type: "object", properties: { site: { type: "string" } }, required: ["site"] },
				strict: true,
			},
		});
		expect(hosted).toMatchObject({ temperature: 0.2, store: false });

		const local = buildOpenAIChatParams(createLocalModel("llama3.2"), { ...ask, tools: [lookup] });
		expect(local.tools?.[0]?.function.strict).toBeUndefined();
		expect(local.store).toBeUndefined();
	});

	it("gives reasoning models a developer message and effort, and no temperature", () => {
		const params = buildOpenAIChatParams(reasoner, ask, { temperature: 0.2, reasoningEffort: "low" });
		expect(params.messages[0]).toEqual({ role: "developer", content: "You are an EMS operator." });
		expect(params.reasoning_effort).toBe("low");
		expect(params.temperature).toBeUndefined();
	});

	it("clamps streamSimple's xhigh effort to high", async () => {
		const server = serve({ replies: [sseReply("data: [DONE]\n\n")] });
		await streamSimpleOpenAIChat(against(reasoner, server.baseUrl), ask, { apiKey: "k", reasoning: "xhigh" }).result();
		expect(server.chatRequests()[0]!.body.reasoning_effort).toBe("high");
	});

	it("replays a tool round trip with matching sanitized ids, and skips failed turns", () => {
		const longId = "call/with spaces and symbols that goes well beyond the forty character id limit";
		const assistant = (stopReason: AssistantMessage["stopReason"], content: AssistantMessage["content"]): AssistantMessage => ({
			role: "assistant",
			content,
			api: "openai-chat",
			provider: "openai",
			model: "gpt-4.1",
			usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
			stopReason,
			timestamp: 2,
		});
		const messages = convertOpenAIMessages(gpt, {
			messages: [
				user("go"),
				assistant("error", [{ type: "text", text: "half an answer" }]),
				assistant("toolUse", [
					{ type: "thinking", thinking: "private" },
					{ type: "toolCall", id: longId, name: "a", arguments: { x: 1 } },
					{ type: "toolCall", id: "call_2", name: "b", arguments: { __parseError: "bad", __rawJson: "{" } },
				]),
				{ role: "toolResult", toolCallId: longId, toolName: "a", content: [{ type: "text", text: "A out" }], isError: false, timestamp: 3 },
				{ role: "toolResult", toolCallId: "call_2", toolName: "b", content: [], isError: true, timestamp: 4 },
			],
		});
		expect(messages.map((m) => m.role)).toEqual(["user", "assistant", "tool", "tool"]);
		const assistantMsg = messages[1]!;
		if (assistantMsg.role !== "assistant") throw new Error("unexpected role");
		expect(assistantMsg.content).toBeNull();
		const wireId = assistantMsg.tool_calls![0]!.id;
		expect(wireId).toMatch(/^[A-Za-z0-9_-]{1,40}$/);
		expect(messages[2]).toEqual({ role: "tool", tool_call_id: wireId, content: "A out" });
		// The parse-error sentinel is never replayed as arguments, and an empty result gets placeholder text.
		expect(assistantMsg.tool_calls![1]!.function.arguments).toBe("{}");
		expect(messages[3]).toEqual({ role: "tool", tool_call_id: "call_2", content: "(no output)" });
	});

	it("moves tool-result images into a user turn, or a placeholder for text-only models", () => {
		const context: Context = {
			messages: [
				user("plot it"),
				{
					role: "toolResult",
					toolCallId: "c1",
					toolName: "chart",
					content: [{ type: "image", data: "AAAA", mimeType: "image/png" }],
					isError: false,
					timestamp: 2,
				},
			],
		};
		const vision = convertOpenAIMessages(gpt, context);
		expect(vision[1]).toEqual({ role: "tool", tool_call_id: "c1", content: "(see attached image)" });
		expect(vision[2]).toMatchObject({
			role: "user",
			content: [{ type: "text" }, { type: "image_url", image_url: { url: "data:image/png;base64,AAAA" } }],
		});
		const textOnly = convertOpenAIMessages(createLocalModel("llama3.2"), context);
		expect(JSON.stringify(textOnly[2])).toContain("does not accept images");
		expect(JSON.stringify(textOnly)).not.toContain("AAAA");
	});
});
