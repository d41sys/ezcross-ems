import { afterEach, describe, expect, it } from "bun:test";
import {
	createLocalModel,
	DEFAULT_LOCAL_BASE_URL,
	discoverLocalModels,
	getModel,
	getModels,
	getProviders,
	isKeylessProvider,
	LocalServerError,
	resolveLocalBaseUrl,
} from "../src/index.ts";
import { type FakeOpenAIServer, type Reply, startOpenAIServer } from "./openai-server.ts";

let servers: FakeOpenAIServer[] = [];

function serve(models: Reply) {
	const server = startOpenAIServer({ models });
	servers.push(server);
	return server;
}

afterEach(() => {
	for (const server of servers) server.stop();
	servers = [];
});

describe("EZC_LOCAL_BASE_URL", () => {
	it("defaults to Ollama and normalizes whatever the user typed to end in /v1", () => {
		expect(resolveLocalBaseUrl({})).toBe(DEFAULT_LOCAL_BASE_URL);
		expect(resolveLocalBaseUrl({ EZC_LOCAL_BASE_URL: "  " })).toBe(DEFAULT_LOCAL_BASE_URL);
		expect(resolveLocalBaseUrl({ EZC_LOCAL_BASE_URL: "http://gpu-box:8000" })).toBe("http://gpu-box:8000/v1");
		expect(resolveLocalBaseUrl({ EZC_LOCAL_BASE_URL: "http://gpu-box:8000/v1///" })).toBe("http://gpu-box:8000/v1");
	});
});

describe("discoverLocalModels", () => {
	it("lists served models sorted by id, using the context length the server reports", async () => {
		const server = serve(() =>
			Response.json({
				object: "list",
				data: [
					{ id: "qwen3:8b", object: "model" },
					{ id: "llama3.2:3b", max_model_len: 32_768 },
					{ id: "", object: "model" },
					{ object: "model" },
				],
			}),
		);
		const models = await discoverLocalModels({ baseUrl: server.baseUrl });
		expect(models.map((m) => m.id)).toEqual(["llama3.2:3b", "qwen3:8b"]);
		expect(models[0]).toMatchObject({ provider: "local", api: "openai-chat", baseUrl: server.baseUrl, contextWindow: 32_768 });
		// A context window smaller than the default output cap lowers the cap with it.
		expect(createLocalModel("tiny", server.baseUrl, { contextWindow: 4096 }).maxTokens).toBe(4096);
		expect(models[1]!.contextWindow).toBeGreaterThan(models[1]!.maxTokens);
		expect(server.requests[0]).toMatchObject({ method: "GET", path: "/v1/models" });
	});

	it("tells the user how to start the server when nothing is listening", async () => {
		const dead = startOpenAIServer();
		const baseUrl = dead.baseUrl;
		dead.stop();
		const error = await discoverLocalModels({ baseUrl }).catch((e: unknown) => e);
		expect(error).toBeInstanceOf(LocalServerError);
		expect((error as LocalServerError).message).toContain(`Cannot reach the local model server at ${baseUrl}`);
		expect((error as LocalServerError).message).toContain("EZC_LOCAL_BASE_URL");
		expect((error as LocalServerError).message).toContain("ollama serve");
	});

	it("reports an HTTP failure and a non-OpenAI payload distinctly", async () => {
		const failing = serve(() => new Response("nope", { status: 503, statusText: "Service Unavailable" }));
		await expect(discoverLocalModels({ baseUrl: failing.baseUrl })).rejects.toThrow(/answered 503 Service Unavailable on GET \/models/);
		const foreign = serve(() => Response.json({ models: [{ name: "x" }] }));
		await expect(discoverLocalModels({ baseUrl: foreign.baseUrl })).rejects.toThrow(/did not return an OpenAI-style model list/);
		const html = serve(() => new Response("<html></html>", { headers: { "content-type": "text/html" } }));
		await expect(discoverLocalModels({ baseUrl: html.baseUrl })).rejects.toThrow(/did not return an OpenAI-style model list/);
	});

	it("gives up on a server that accepts the connection but never answers", async () => {
		const hung = serve(() => new Promise<Response>(() => {}));
		const error = await discoverLocalModels({ baseUrl: hung.baseUrl, timeoutMs: 100 }).catch((e: unknown) => e);
		expect(error).toBeInstanceOf(LocalServerError);
		expect((error as LocalServerError).message).toContain("no answer within 100 ms");
	});

	it("lets a caller abort discovery without reclassifying it as a server problem", async () => {
		const hung = serve(() => new Promise<Response>(() => {}));
		const controller = new AbortController();
		const pending = discoverLocalModels({ baseUrl: hung.baseUrl, signal: controller.signal });
		controller.abort(new Error("user cancelled"));
		const error = await pending.catch((e: unknown) => e);
		expect(error).not.toBeInstanceOf(LocalServerError);
	});
});

describe("provider catalog", () => {
	it("lists OpenAI models on the chat adapter and keeps local out of the static catalog", () => {
		expect(getProviders()).toEqual(expect.arrayContaining(["anthropic", "openai", "local"]));
		expect(getModels("openai").every((m) => m.api === "openai-chat" && m.provider === "openai")).toBe(true);
		expect(getModel("openai", "gpt-5")?.reasoning).toBe(true);
		expect(getModels("local")).toEqual([]);
		expect(isKeylessProvider("local")).toBe(true);
		expect(isKeylessProvider("openai")).toBe(false);
	});
});
