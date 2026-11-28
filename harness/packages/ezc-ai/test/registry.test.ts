import { afterEach, describe, expect, it } from "bun:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	AssistantMessageEventStreamImpl,
	AuthStorage,
	calculateCost,
	clearCustomApis,
	complete,
	type Context,
	emptyUsage,
	getCustomApi,
	getModel,
	getModels,
	type Model,
	parseStreamingJson,
	registerCustomApi,
	setAuthStorage,
	stream,
	unregisterCustomApis,
} from "../src/index.ts";
import { fakeFetch, fixture, sseResponse } from "./helpers.ts";

const ask: Context = { messages: [{ role: "user", content: "hi", timestamp: 1 }] };

afterEach(() => {
	clearCustomApis();
	setAuthStorage(undefined);
});

describe("model registry", () => {
	it("returns copies so callers cannot mutate the catalog list", () => {
		getModels("anthropic").pop();
		expect(getModels("anthropic")).toHaveLength(3);
	});

	it("prices usage per million tokens", () => {
		const usage = { ...emptyUsage(), input: 1_000_000, output: 2_000_000, cacheRead: 1_000_000, cacheWrite: 0 };
		const cost = calculateCost(getModel("anthropic", "claude-haiku-4-5") as Model, usage);
		expect(cost).toEqual({ input: 1, output: 10, cacheRead: 0.1, cacheWrite: 0, total: 11.1 });
	});
});

describe("custom API registry", () => {
	it("rejects built-in names and dispatches registered ones", async () => {
		expect(() => registerCustomApi("anthropic-messages", () => new AssistantMessageEventStreamImpl())).toThrow(
			"reserved",
		);
		const seen: Array<string | undefined> = [];
		registerCustomApi(
			"ems-local",
			(model, _context, options) => {
				seen.push(options?.apiKey);
				const out = new AssistantMessageEventStreamImpl();
				const message = {
					role: "assistant" as const,
					content: [{ type: "text" as const, text: "local" }],
					api: model.api,
					provider: model.provider,
					model: model.id,
					usage: emptyUsage(),
					stopReason: "stop" as const,
					timestamp: 0,
				};
				out.push({ type: "done", reason: "stop", message });
				return out;
			},
			"ext-a",
		);
		const local: Model = { ...(getModel("anthropic", "claude-haiku-4-5") as Model), api: "ems-local" };
		const message = await complete(local, ask, { apiKey: "k" });
		expect(message.content).toEqual([{ type: "text", text: "local" }]);
		expect(seen).toEqual(["k"]);
		unregisterCustomApis("ext-a");
		expect(getCustomApi("ems-local")).toBeUndefined();
		expect(() => stream(local, ask, { apiKey: "k" })).toThrow('No API provider registered for api "ems-local"');
	});
});

describe("stream/complete entry points", () => {

	it("resolves the key from the credential store when none is passed", async () => {
		const home = mkdtempSync(join(tmpdir(), "ezc-stream-"));
		try {
			setAuthStorage(
				new AuthStorage({
					home,
					platform: "darwin",
					env: {},
					runCommand: async () => ({ exitCode: 0, stdout: "sk-from-keychain\n", stderr: "" }),
				}),
			);
			const body = await fixture("text.sse");
			const { fetchFn, requests } = fakeFetch([() => sseResponse(body)]);
			const sonnet = getModel("anthropic", "claude-sonnet-4-5") as Model;
			const events: string[] = [];
			const s = stream(sonnet, ask, { fetch: fetchFn });
			for await (const event of s) events.push(event.type);
			expect(events[0]).toBe("start");
			expect(events.at(-1)).toBe("done");
			expect((await s.result()).stopReason).toBe("stop");
			expect(requests[0]!.headers["x-api-key"]).toBe("sk-from-keychain");
		} finally {
			rmSync(home, { recursive: true, force: true });
		}
	});

	it("turns a failing credential lookup into an error message", async () => {
		setAuthStorage({
			getApiKey: async () => {
				throw new Error("store exploded");
			},
		} as unknown as AuthStorage);
		const message = await complete(getModel("anthropic", "claude-haiku-4-5") as Model, ask);
		expect(message).toMatchObject({ stopReason: "error", errorMessage: "store exploded" });
	});
});

describe("parseStreamingJson", () => {
	it("repairs truncated objects, strings and arrays", () => {
		// Widen to unknown so toEqual accepts any expected shape.
		const repair = (text: string): unknown => parseStreamingJson(text);
		expect(repair("")).toEqual({});
		expect(repair('{"a": 1}')).toEqual({ a: 1 });
		expect(repair('{"site": "Beng')).toEqual({ site: "Beng" });
		expect(repair('{"a": [1, 2')).toEqual({ a: [1, 2] });
		expect(repair('{"a": 1, "b"')).toEqual({ a: 1 });
		expect(repair('{"a": 1, "b":')).toEqual({ a: 1 });
		expect(repair('{"a": "x\\')).toEqual({ a: "x" });
		expect(repair('{"n": {"m": tr')).toEqual({ n: {} });
		expect(repair("not json")).toEqual({});
	});
});
