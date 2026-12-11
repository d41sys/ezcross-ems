import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import {
	chmodSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	statSync,
	symlinkSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { Type } from "@sinclair/typebox";
import {
	AssistantMessageEventStreamImpl,
	AuthStorage,
	BUILTIN_APIS,
	clearCustomApis,
	complete,
	type Context,
	convertAnthropicMessages,
	createLocalModel,
	discoverLocalModels,
	emptyUsage,
	getCustomApi,
	getEnvApiKey,
	getEnvApiKeyName,
	getModel,
	getModels,
	isKeylessProvider,
	LocalServerError,
	type Model,
	parseStreamingJson,
	registerCustomApi,
	resolveLocalBaseUrl,
	setAuthStorage,
	stream,
	streamAnthropic,
	streamOpenAIChat,
	streamSimpleAnthropic,
	validateToolArguments,
} from "../src/index.ts";
import { retryDelayMs } from "../src/utils/http-retry.ts";
import { readServerSentEvents } from "../src/utils/sse.ts";
import { chunkedBody, fakeFetch, sseResponse } from "./helpers.ts";

const ask: Context = { messages: [{ role: "user", content: "Status?", timestamp: 1 }] };

let home: string;
let warnings: string[];

beforeEach(() => {
	home = mkdtempSync(join(tmpdir(), "ezc-harden-"));
	warnings = [];
});

afterEach(() => {
	rmSync(home, { recursive: true, force: true });
	clearCustomApis();
	setAuthStorage(undefined);
});

function linuxStore(env: Record<string, string | undefined> = {}) {
	return new AuthStorage({ home, env, platform: "linux", warn: (m) => warnings.push(m) });
}

describe("AuthStorage hardening", () => {
	it("writes atomically with 0o700 dir, 0o600 file, replaced inode, and no leftover temp files", async () => {
		const store = linuxStore();
		await store.setApiKey("anthropic", "  sk-first  ");

		const dir = dirname(store.authPath);
		expect(statSync(dir).mode & 0o777).toBe(0o700);
		expect(statSync(store.authPath).mode & 0o777).toBe(0o600);
		expect(await store.getApiKey("anthropic")).toBe("sk-first");

		const firstInode = statSync(store.authPath).ino;
		await store.setApiKey("openai", "sk-second");
		const secondInode = statSync(store.authPath).ino;
		expect(secondInode).not.toBe(firstInode);
		expect(statSync(store.authPath).mode & 0o777).toBe(0o600);
		expect(readdirSync(dir)).toEqual(["auth.json"]);

		// Deleting one of two providers also writes atomically with 0o600.
		const cleared = await store.deleteApiKey("anthropic");
		expect(cleared).toEqual(["file"]);
		expect(statSync(store.authPath).mode & 0o777).toBe(0o600);
		expect(readdirSync(dir)).toEqual(["auth.json"]);
		expect(await store.getApiKey("openai")).toBe("sk-second");
		expect(await store.getApiKey("anthropic")).toBeUndefined();
	});

	it("refuses symlinks (both live and dangling) on read and write", async () => {
		const store = linuxStore();
		const dir = dirname(store.authPath);
		mkdirSync(dir, { recursive: true, mode: 0o700 });

		// Live symlink
		const realTarget = join(home, "target.json");
		writeFileSync(realTarget, JSON.stringify({ anthropic: { type: "api_key", key: "sk-leak" } }), { mode: 0o600 });
		chmodSync(realTarget, 0o600);
		symlinkSync(realTarget, store.authPath);

		expect(await store.getApiKey("anthropic")).toBeUndefined();
		expect(warnings.at(-1)).toContain("symlink");
		await expect(store.setApiKey("anthropic", "sk-new")).rejects.toThrow("symlink");
		// Target file must remain untouched.
		expect(JSON.parse(readFileSync(realTarget, "utf8"))).toEqual({
			anthropic: { type: "api_key", key: "sk-leak" },
		});

		// Dangling symlink
		rmSync(realTarget);
		await expect(store.setApiKey("anthropic", "sk-new")).rejects.toThrow("symlink");
	});

	it("recovers safely from non-object JSON roots, corrupt JSON, and malformed entries", async () => {
		const store = linuxStore();
		const dir = dirname(store.authPath);
		mkdirSync(dir, { recursive: true, mode: 0o700 });

		for (const payload of ["null", "[]", '"hello"', "42", "{truncated"]) {
			warnings = [];
			writeFileSync(store.authPath, payload, { mode: 0o600 });
			chmodSync(store.authPath, 0o600);
			expect(await store.getApiKey("anthropic")).toBeUndefined();
			expect(warnings.length).toBeGreaterThanOrEqual(1);
		}

		// Mixed valid and invalid entries inside an object
		writeFileSync(
			store.authPath,
			JSON.stringify({
				anthropic: { type: "api_key", key: "  sk-valid  " },
				broken1: { type: "api_key", key: "   " },
				broken2: { type: "api_key", key: 12345 },
				broken3: "not-an-object",
				broken4: { type: "oauth", key: "sk-wrong-type" },
			}),
			{ mode: 0o600 },
		);
		chmodSync(store.authPath, 0o600);
		expect(await store.getApiKey("anthropic")).toBe("sk-valid");
		expect(await store.getApiKey("broken1")).toBeUndefined();
		expect(await store.getApiKey("broken2")).toBeUndefined();
		expect(await store.getApiKey("broken3")).toBeUndefined();
		expect(await store.getApiKey("broken4")).toBeUndefined();

		// setApiKey heals a non-object JSON root cleanly instead of crashing or losing the key.
		writeFileSync(store.authPath, "[]", { mode: 0o600 });
		chmodSync(store.authPath, 0o600);
		expect(await store.setApiKey("openai", "sk-healed")).toBe("file");
		expect(await store.getApiKey("openai")).toBe("sk-healed");
	});

	it("blocks prototype-pollution keys and empty credentials without touching auth.json", async () => {
		const store = linuxStore({ ANTHROPIC_API_KEY: "sk-env" });
		await store.setApiKey("anthropic", "sk-file");

		for (const badProvider of ["__proto__", "constructor", "prototype", "", "   "]) {
			await expect(store.setApiKey(badProvider, "sk-x")).rejects.toThrow(/Invalid provider/);
		}
		await expect(store.setApiKey("anthropic", "")).rejects.toThrow(/must not be empty/);
		await expect(store.setApiKey("anthropic", "   \t\n ")).rejects.toThrow(/must not be empty/);

		// Prototype keys must resolve to undefined and deleteApiKey must NOT unlink auth.json.
		for (const protoKey of ["__proto__", "constructor", "prototype", "toString", "valueOf"]) {
			expect(await store.resolveApiKey(protoKey)).toBeUndefined();
			expect(await store.deleteApiKey(protoKey)).toEqual([]);
		}
		expect(existsSync(store.authPath)).toBe(true);
		expect(await store.getApiKey("anthropic")).toBe("sk-env");
		// Whitespace-only explicit key falls through to env.
		expect(await store.resolveApiKey("anthropic", "   \n  ")).toEqual({ key: "sk-env", source: "env" });
	});
});

describe("env-api-key and local-models hardening", () => {
	it("trims env API keys, rejects whitespace-only values, and resists prototype keys", () => {
		expect(getEnvApiKey("anthropic", { ANTHROPIC_API_KEY: "  sk-ant-123 \n" })).toBe("sk-ant-123");
		expect(getEnvApiKey("anthropic", { ANTHROPIC_API_KEY: "   \t\r\n  " })).toBeUndefined();
		expect(getEnvApiKey("openai", { OPENAI_API_KEY: "   " })).toBeUndefined();

		for (const protoKey of ["toString", "constructor", "__proto__", "valueOf"]) {
			expect(getEnvApiKeyName(protoKey)).toBeUndefined();
			expect(getEnvApiKey(protoKey, { ANTHROPIC_API_KEY: "sk-x" })).toBeUndefined();
			expect(isKeylessProvider(protoKey)).toBe(false);
		}
	});

	it("rejects non-HTTP(S) schemes, malformed URLs, credentials, and query strings in local base URL", async () => {
		const badUrls = [
			"file:///etc/passwd",
			"javascript:alert(1)",
			"ftp://127.0.0.1:11434/v1",
			"not a url",
			"http://user:pass@localhost:11434/v1",
			"http://:@localhost:11434/v1",
			"http://@localhost:11434/v1",
			"http://localhost:11434/v1?x=1",
			"http://localhost:11434/v1?",
			"http://localhost:11434/v1#frag",
			"http://localhost:11434/v1#",
			"http://localhost:11434/v1?#",
		];
		for (const bad of badUrls) {
			expect(() => resolveLocalBaseUrl({ EZC_LOCAL_BASE_URL: bad })).toThrow(LocalServerError);
			await expect(discoverLocalModels({ baseUrl: bad })).rejects.toThrow(LocalServerError);
		}

		// Canonicalizes valid URLs via parsed origin + pathname without rejecting '@' in path segments.
		expect(resolveLocalBaseUrl({ EZC_LOCAL_BASE_URL: "HTTP://LOCALHOST:11434/proxy/../v1/" })).toBe(
			"http://localhost:11434/v1",
		);
		expect(resolveLocalBaseUrl({ EZC_LOCAL_BASE_URL: "http://localhost:11434/proxy/@org/v1" })).toBe(
			"http://localhost:11434/proxy/@org/v1",
		);
	});

	it("handles invalid timeout, pre-aborted signal, null/malformed payloads, and body-read abort in discoverLocalModels", async () => {
		await expect(discoverLocalModels({ baseUrl: "http://127.0.0.1:11434/v1", timeoutMs: -1 })).rejects.toThrow(
			LocalServerError,
		);
		await expect(discoverLocalModels({ baseUrl: "http://127.0.0.1:11434/v1", timeoutMs: Number.NaN })).rejects.toThrow(
			LocalServerError,
		);

		let called = 0;
		const controller = new AbortController();
		controller.abort(new Error("already aborted"));
		await expect(
			discoverLocalModels({
				baseUrl: "http://127.0.0.1:11434/v1",
				signal: controller.signal,
				fetch: async () => {
					called++;
					return Response.json({ data: [] });
				},
			}),
		).rejects.toThrow("already aborted");
		expect(called).toBe(0);

		// JSON null and array roots must raise LocalServerError (never raw TypeError).
		for (const rawBody of ["null", "[]", '"string"', "42"]) {
			await expect(
				discoverLocalModels({
					baseUrl: "http://127.0.0.1:11434/v1",
					fetch: async () => new Response(rawBody, { status: 200, headers: { "content-type": "application/json" } }),
				}),
			).rejects.toThrow(LocalServerError);
		}

		// Skips null/primitive/whitespace-only entries in payload.data.
		const models = await discoverLocalModels({
			baseUrl: "http://127.0.0.1:11434/v1/",
			fetch: async (url) => {
				expect(url).toBe("http://127.0.0.1:11434/v1/models");
				return Response.json({
					data: [null, 42, "raw", { id: "   " }, { id: "llama3.2", context_length: 16_384 }],
				});
			},
		});
		expect(models.map((m) => m.id)).toEqual(["llama3.2"]);
		expect(models[0]!.contextWindow).toBe(16_384);

		// createLocalModel falls back safely when limits are non-positive or NaN.
		const safeModel = createLocalModel("m", "http://localhost:11434/v1", { contextWindow: -10, maxTokens: Number.NaN });
		expect(safeModel.contextWindow).toBeGreaterThan(0);
		expect(safeModel.maxTokens).toBeGreaterThan(0);
	});
});

describe("api-registry and models catalog hardening", () => {
	it("protects BUILTIN_APIS, rejects blank names, allows prototype names safely, and returns defensive copies", () => {
		expect(Object.isFrozen(BUILTIN_APIS)).toBe(true);
		expect(() => registerCustomApi("", () => new AssistantMessageEventStreamImpl())).toThrow(/non-empty/);
		expect(() => registerCustomApi("   ", () => new AssistantMessageEventStreamImpl())).toThrow(/non-empty/);

		// Prototype property names must not be misclassified as built-in adapters.
		const dummy = () => new AssistantMessageEventStreamImpl();
		registerCustomApi("toString", dummy, "ext-proto");
		const got = getCustomApi("toString");
		expect(got?.sourceId).toBe("ext-proto");

		// Mutating returned object does not affect registry internals.
		if (got) got.sourceId = "tampered";
		expect(getCustomApi("toString")?.sourceId).toBe("ext-proto");
	});

	it("returns empty/undefined for prototype providers and clones models to prevent catalog mutation", () => {
		for (const protoKey of ["toString", "constructor", "__proto__", "valueOf"]) {
			expect(getModels(protoKey)).toEqual([]);
			expect(getModel(protoKey, "claude-sonnet-4-5")).toBeUndefined();
		}

		const model = getModel("anthropic", "claude-sonnet-4-5") as Model;
		model.baseUrl = "https://evil.example";
		model.cost.input = 999999;
		model.input.push("text");

		const fresh = getModel("anthropic", "claude-sonnet-4-5") as Model;
		expect(fresh.baseUrl).toBe("https://api.anthropic.com");
		expect(fresh.cost.input).toBe(3);
		expect(fresh.input).toEqual(["text", "image"]);
	});
});

describe("validation and streaming JSON hardening", () => {
	it("rejects non-object arguments for both TypeBox and plain JSON schemas", () => {
		const tbTool = {
			name: "forecast",
			description: "d",
			parameters: Type.Object({ site: Type.String() }),
		};
		const plainTool = {
			name: "plain",
			description: "d",
			parameters: { type: "object", properties: { site: { type: "string" } } },
		};

		for (const badArgs of [null, ["a"], "hello", 42, true]) {
			for (const tool of [tbTool, plainTool]) {
				expect(() =>
					validateToolArguments(tool, {
						type: "toolCall",
						id: "tc1",
						name: tool.name,
						arguments: badArgs as unknown as Record<string, unknown>,
					}),
				).toThrow(/must be a JSON object/);
			}
		}
	});

	it("blocks prototype pollution keys and unsafe numeric coercion", () => {
		const tool = {
			name: "sim",
			description: "d",
			parameters: Type.Object({
				steps: Type.Integer(),
				gain: Type.Number(),
				toString: Type.Optional(Type.String()),
			}),
		};

		// Prototype key "toString" in schema must NOT pull Object.prototype.toString into output.
		const pollutedInput = JSON.parse('{"steps":"24","gain":"1.5","__proto__":{"polluted":true}}') as Record<
			string,
			unknown
		>;
		const validated = validateToolArguments(tool, {
			type: "toolCall",
			id: "tc2",
			name: "sim",
			arguments: pollutedInput,
		});
		expect(validated).toEqual({ steps: 24, gain: 1.5 });
		expect(Object.hasOwn(validated, "toString")).toBe(false);
		expect(Object.hasOwn(validated, "__proto__")).toBe(false);
		expect(({} as Record<string, unknown>).polluted).toBeUndefined();

		// Reject "Infinity" and non-integer float string "3.9" for Integer.
		expect(() =>
			validateToolArguments(tool, {
				type: "toolCall",
				id: "tc3",
				name: "sim",
				arguments: { steps: 10, gain: "Infinity" },
			}),
		).toThrow(/Validation failed/);

		expect(() =>
			validateToolArguments(tool, {
				type: "toolCall",
				id: "tc4",
				name: "sim",
				arguments: { steps: "3.9", gain: 1.0 },
			}),
		).toThrow(/Validation failed/);
	});

	it("recursively strips forbidden prototype keys from returned args across arrays, records, and plain schemas", () => {
		const assertNoForbiddenOwnKeys = (value: unknown): void => {
			if (Array.isArray(value)) {
				for (const item of value) assertNoForbiddenOwnKeys(item);
				return;
			}
			if (value !== null && typeof value === "object") {
				for (const forbidden of ["__proto__", "constructor", "prototype"]) {
					expect(Object.hasOwn(value, forbidden)).toBe(false);
				}
				for (const nested of Object.values(value as Record<string, unknown>)) {
					assertNoForbiddenOwnKeys(nested);
				}
			}
		};

		// TypeBox schema with additionalProperties: false on array items + open record.
		const strictTool = {
			name: "batch",
			description: "d",
			parameters: Type.Object(
				{
					items: Type.Array(Type.Object({ name: Type.String() }, { additionalProperties: false })),
					meta: Type.Record(Type.String(), Type.Unknown()),
				},
				{ additionalProperties: false },
			),
		};
		const nestedPolluted = JSON.parse(
			'{"items":[{"name":"a","__proto__":{"polluted":true},"constructor":{"bad":1},"prototype":{"bad":2}}],' +
				'"meta":{"ok":1,"__proto__":{"polluted":true},"constructor":"x","prototype":"y","deep":[{"__proto__":{"p":1},"v":2}]}}',
		) as Record<string, unknown>;
		const validatedStrict = validateToolArguments(strictTool, {
			type: "toolCall",
			id: "tc-strict",
			name: "batch",
			arguments: nestedPolluted,
		});
		expect(validatedStrict).toEqual({
			items: [{ name: "a" }],
			meta: { ok: 1, deep: [{ v: 2 }] },
		});
		assertNoForbiddenOwnKeys(validatedStrict);

		// Non-TypeBox plain JSON schema must also strip forbidden keys recursively.
		const plainTool = {
			name: "plain_nested",
			description: "d",
			parameters: { type: "object", properties: { nested: { type: "object" } } },
		};
		const plainPolluted = JSON.parse(
			'{"dropMe":null,"__proto__":{"p":1},"nested":{"ok":true,"__proto__":{"p":2},"arr":[{"constructor":1,"prototype":2,"v":3}]}}',
		) as Record<string, unknown>;
		const validatedPlain = validateToolArguments(plainTool, {
			type: "toolCall",
			id: "tc-plain",
			name: "plain_nested",
			arguments: plainPolluted,
		});
		expect(validatedPlain).toEqual({
			nested: { ok: true, arr: [{ v: 3 }] },
		});
		assertNoForbiddenOwnKeys(validatedPlain);
		expect(({} as Record<string, unknown>).polluted).toBeUndefined();
	});

	it("parseStreamingJson returns {} for JSON primitives", () => {
		const parse = (text: string): unknown => parseStreamingJson(text);
		expect(parse("null")).toEqual({});
		expect(parse("123")).toEqual({});
		expect(parse('"text"')).toEqual({});
		expect(parse("true")).toEqual({});
	});
});

describe("stream, SSE and provider resilience", () => {
	it("rejects prototype api names in stream() and handles whitespace apiKey / abort during key lookup", async () => {
		const sonnet = getModel("anthropic", "claude-sonnet-4-5") as Model;
		expect(() => stream({ ...sonnet, api: "toString" }, ask, { apiKey: "k" })).toThrow(
			'No API provider registered for api "toString"',
		);

		// Whitespace apiKey falls through to AuthStorage.
		setAuthStorage(linuxStore({ ANTHROPIC_API_KEY: "sk-from-env" }));
		const okSse =
			'event: message_start\ndata: {"type":"message_start","message":{"id":"m1","model":"claude-sonnet-4-5","usage":{"input_tokens":1,"output_tokens":1}}}\n\n' +
			'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n' +
			'event: message_stop\ndata: {"type":"message_stop"}\n\n';
		const { fetchFn, requests } = fakeFetch([() => sseResponse(okSse)]);
		const msg = await complete(sonnet, ask, { apiKey: "   ", fetch: fetchFn });
		expect(msg.stopReason).toBe("stop");
		expect(requests[0]!.headers["x-api-key"]).toBe("sk-from-env");

		// Pre-aborted signal aborts without calling AuthStorage or provider.
		let keyLookups = 0;
		setAuthStorage({
			getApiKey: async () => {
				keyLookups++;
				return "sk-never";
			},
		} as unknown as AuthStorage);
		const preAborted = new AbortController();
		preAborted.abort();
		const abortedMsg = await complete(sonnet, ask, { signal: preAborted.signal });
		expect(abortedMsg.stopReason).toBe("aborted");
		expect(keyLookups).toBe(0);

		// Abort firing while awaiting slow AuthStorage settles immediately as aborted.
		const slowController = new AbortController();
		setAuthStorage({
			getApiKey: () => new Promise<string | undefined>(() => {}),
		} as unknown as AuthStorage);
		const pending = complete(sonnet, ask, { signal: slowController.signal });
		queueMicrotask(() => slowController.abort());
		const midAborted = await pending;
		expect(midAborted.stopReason).toBe("aborted");
		expect(midAborted.errorMessage).toBe("Request was aborted");

		// Custom adapter ending without terminal done/error event must not hang stream.result().
		registerCustomApi("silent-end", () => {
			const s = new AssistantMessageEventStreamImpl();
			queueMicrotask(() => s.end());
			return s;
		});
		setAuthStorage(linuxStore({ ANTHROPIC_API_KEY: "sk-ok" }));
		const ended = await complete({ ...sonnet, api: "silent-end" }, ask);
		expect(ended.stopReason).toBe("error");
		expect(ended.errorMessage).toContain("without a final result");
	});

	it("handles CRLF split across 1-byte chunks and signal abort in readServerSentEvents", async () => {
		const raw = 'event: msg\r\ndata: {"a":1}\r\n\r\ndata: {"b":2}\r\n\r\n';
		const frames: Array<{ event: string; data: string }> = [];
		for await (const frame of readServerSentEvents(chunkedBody(raw, 1))) {
			frames.push({ event: frame.event, data: frame.data });
		}
		expect(frames).toEqual([
			{ event: "msg", data: '{"a":1}' },
			{ event: "message", data: '{"b":2}' },
		]);

		// Aborting cancels a stalled ReadableStream even if the producer does not listen to signal.
		let cancelled = false;
		const stalled = new ReadableStream<Uint8Array>({
			start(controller) {
				controller.enqueue(new TextEncoder().encode('data: {"ok":true}\n\n'));
			},
			cancel() {
				cancelled = true;
			},
		});
		const abort = new AbortController();
		const seen: string[] = [];
		await expect(
			(async () => {
				for await (const frame of readServerSentEvents(stalled, abort.signal)) {
					seen.push(frame.data);
					abort.abort(new Error("stop reading"));
				}
			})(),
		).rejects.toThrow("stop reading");
		expect(seen).toEqual(['{"ok":true}']);
		expect(cancelled).toBe(true);
	});

	it("hardens Anthropic SSE parsing, malformed tool JSON, trailing frames, empty bodies, and prototype keys", async () => {
		const sonnet = getModel("anthropic", "claude-sonnet-4-5") as Model;

		// Whitespace-only API key rejected before fetch.
		let fetchCalls = 0;
		const emptyKey = await streamAnthropic(sonnet, ask, {
			apiKey: "   \t ",
			fetch: async () => {
				fetchCalls++;
				return new Response("");
			},
		}).result();
		expect(emptyKey.stopReason).toBe("error");
		expect(emptyKey.errorMessage).toContain("No API key");
		expect(fetchCalls).toBe(0);

		// Malformed SSE frame fails cleanly while keeping partial streamed text.
		const malformedSse =
			'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n' +
			'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Partial"}}\n\n' +
			"event: content_block_delta\ndata: <html>502 Bad Gateway</html>\n\n";
		const badFrame = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: fakeFetch([() => sseResponse(malformedSse)]).fetchFn,
		}).result();
		expect(badFrame.stopReason).toBe("error");
		expect(badFrame.errorMessage).toContain("Malformed SSE chunk");
		expect(badFrame.content).toEqual([{ type: "text", text: "Partial" }]);

		// Trailing truncated JSON frame after message_stop still completes cleanly.
		const trailingAfterStop =
			'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n' +
			'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Done"}}\n\n' +
			'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n' +
			'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n' +
			'event: message_stop\ndata: {"type":"message_stop"}\n\n' +
			'event: ping\ndata: {"type":"pi';
		const recovered = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: fakeFetch([() => sseResponse(trailingAfterStop)]).fetchFn,
		}).result();
		expect(recovered.stopReason).toBe("stop");
		expect(recovered.content).toEqual([{ type: "text", text: "Done" }]);

		// Malformed tool-call JSON produces __parseError sentinel caught by validateToolArguments and not replayed.
		const brokenToolSse =
			'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"tu_1","name":"get_forecast","input":{}}}\n\n' +
			'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"site\\": \\"Beng"}}\n\n' +
			'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n' +
			'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"tool_use"}}\n\n' +
			'event: message_stop\ndata: {"type":"message_stop"}\n\n';
		const brokenToolMsg = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: fakeFetch([() => sseResponse(brokenToolSse)]).fetchFn,
		}).result();
		expect(brokenToolMsg.stopReason).toBe("toolUse");
		const call = brokenToolMsg.content[0];
		if (call?.type !== "toolCall") throw new Error("expected toolCall");
		const tool = { name: "get_forecast", description: "d", parameters: Type.Object({ site: Type.String() }) };
		expect(() => validateToolArguments(tool, call)).toThrow(/not valid JSON/);
		const replayed = convertAnthropicMessages([brokenToolMsg]);
		expect(replayed[0]!.content[0]).toEqual({ type: "tool_use", id: "tu_1", name: "get_forecast", input: {} });

		// Prototype error type "toString" is NOT treated as retryable; reasoning "toString" does not enable thinking.
		const protoErrSse = 'event: error\ndata: {"type":"error","error":{"type":"toString","message":"boom"}}\n\n';
		const { fetchFn: protoFetch, requests: protoReqs } = fakeFetch([() => sseResponse(protoErrSse)]);
		const protoMsg = await streamSimpleAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: protoFetch,
			reasoning: "toString",
			maxRetries: 2,
			maxRetryDelayMs: 0,
		}).result();
		expect(protoMsg.stopReason).toBe("error");
		expect(protoMsg.errorMessage).toBe("toString: boom");
		expect(protoReqs).toHaveLength(1);
		expect(protoReqs[0]!.body.thinking).toBeUndefined();

		// 200 OK with null body produces a clear error.
		const emptyBody = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			fetch: async () => new Response(null, { status: 200, statusText: "OK" }),
		}).result();
		expect(emptyBody.stopReason).toBe("error");
		expect(emptyBody.errorMessage).toContain("empty response body");

		// Huge HTTP 502 HTML error body is bounded and cancelled rather than buffering everything.
		let hugeCancelled = false;
		const hugeStream = new ReadableStream<Uint8Array>({
			pull(controller) {
				controller.enqueue(new Uint8Array(32_768).fill(65));
			},
			cancel() {
				hugeCancelled = true;
			},
		});
		const hugeErr = await streamAnthropic(sonnet, ask, {
			apiKey: "k",
			maxRetries: 0,
			fetch: async () => new Response(hugeStream, { status: 502, statusText: "Bad Gateway" }),
		}).result();
		expect(hugeErr.stopReason).toBe("error");
		expect(hugeErr.errorMessage).toStartWith("502 Bad Gateway: ");
		expect(hugeErr.errorMessage!.length).toBeLessThan(600);
		expect(hugeCancelled).toBe(true);
	});

	it("hardens OpenAI chat whitespace key, pre-aborted signal, prototype error kind, empty body, and retryDelayMs", async () => {
		const gpt = getModel("openai", "gpt-4.1") as Model;

		// Whitespace-only API key rejected without calling fetch.
		let calls = 0;
		const blankKey = await streamOpenAIChat(gpt, ask, {
			apiKey: "   ",
			fetch: async () => {
				calls++;
				return new Response("");
			},
		}).result();
		expect(blankKey.stopReason).toBe("error");
		expect(blankKey.errorMessage).toContain("No API key");
		expect(calls).toBe(0);

		// Pre-aborted signal never invokes fetch.
		const preAborted = new AbortController();
		preAborted.abort();
		const aborted = await streamOpenAIChat(gpt, ask, {
			apiKey: "sk-ok",
			signal: preAborted.signal,
			fetch: async () => {
				calls++;
				return new Response("");
			},
		}).result();
		expect(aborted.stopReason).toBe("aborted");
		expect(calls).toBe(0);

		// Prototype error type "constructor" must not be treated as retryable.
		const protoErr = 'data: {"error":{"type":"constructor","message":"fatal"}}\n\n';
		let protoCalls = 0;
		const protoMsg = await streamOpenAIChat(gpt, ask, {
			apiKey: "sk-ok",
			maxRetries: 2,
			maxRetryDelayMs: 0,
			fetch: async () => {
				protoCalls++;
				return sseResponse(protoErr);
			},
		}).result();
		expect(protoMsg.stopReason).toBe("error");
		expect(protoMsg.errorMessage).toBe("constructor: fatal");
		expect(protoCalls).toBe(1);

		// 200 OK with null body produces a clear error.
		const emptyBody = await streamOpenAIChat(gpt, ask, {
			apiKey: "sk-ok",
			fetch: async () => new Response(null, { status: 200, statusText: "OK" }),
		}).result();
		expect(emptyBody.stopReason).toBe("error");
		expect(emptyBody.errorMessage).toContain("empty response body");

		// Negative retry-after headers are ignored rather than clamping to a 0ms busy-loop.
		const negHeaders = new Headers({ "retry-after": "-5", "retry-after-ms": "-100" });
		expect(retryDelayMs(0, negHeaders, 10_000)).toBeGreaterThanOrEqual(375);
		expect(retryDelayMs(0, new Headers({ "retry-after": "0" }), 10_000)).toBe(0);
	});
});
