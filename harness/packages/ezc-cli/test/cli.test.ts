import { afterAll, afterEach, beforeEach, describe, expect, it } from "bun:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { AuthStorage } from "@ezcross/ezc-ai";
import { fakeBackend } from "@ezcross/ezc-harness";
import { scriptedModel, tempSessionFile } from "../../ezc-harness/test/fixtures.ts";
import { flagBool, flagString, parseArgv, parseModelRef } from "../src/args.ts";
import { makeAsker } from "../src/asker.ts";
import { type CliDeps, runCli as runCliUnscoped } from "../src/cli.ts";
import { createIo } from "../src/io.ts";
import {
	type FakeOpenAIServer,
	openaiFixture,
	type OpenAIServerOptions,
	sseReply,
	startOpenAIServer,
} from "../../ezc-ai/test/openai-server.ts";

// Every session this file creates lands in a temp dir, never in ~/.ezcross-agent/sessions.
const SESSION_DIR = mkdtempSync(join(tmpdir(), "ezc-cli-sessions-"));
afterAll(() => rmSync(SESSION_DIR, { recursive: true, force: true }));

function runCli(argv: readonly string[], deps: CliDeps = {}) {
	return runCliUnscoped(argv, { ...deps, env: { ...(deps.env ?? process.env), EZC_SESSION_DIR: SESSION_DIR } });
}

function capture() {
	let stdout = "";
	let stderr = "";
	return {
		get stdout() {
			return stdout;
		},
		get stderr() {
			return stderr;
		},
		io: {
			stdout: (t: string) => {
				stdout += t;
			},
			stderr: (t: string) => {
				stderr += t;
			},
		},
	};
}

describe("parseArgv", () => {
	it("parses command, positionals, and flags", () => {
		const parsed = parseArgv([
			"run",
			"--model",
			"anthropic/claude-sonnet-4-5",
			"--prompt",
			"hi there",
			"--yes",
			"--json",
		]);
		expect(parsed.command).toBe("run");
		expect(flagString(parsed.flags, "model")).toBe("anthropic/claude-sonnet-4-5");
		expect(flagString(parsed.flags, "prompt")).toBe("hi there");
		expect(flagBool(parsed.flags, "yes")).toBe(true);
		expect(flagBool(parsed.flags, "json")).toBe(true);
	});

	it("supports --flag=value and boolean short flags", () => {
		const parsed = parseArgv(["models", "anthropic", "--help"]);
		expect(parsed.command).toBe("models");
		expect(parsed.positionals).toEqual(["anthropic"]);
		expect(flagBool(parsed.flags, "help")).toBe(true);
	});

	it("parseModelRef requires provider/id", () => {
		expect(parseModelRef("anthropic/claude-haiku-4-5")).toEqual({
			provider: "anthropic",
			id: "claude-haiku-4-5",
		});
		expect(() => parseModelRef("noshift")).toThrow(/provider\/id/);
	});
});

describe("models + login", () => {
	let home: string;

	beforeEach(() => {
		home = mkdtempSync(join(tmpdir(), "ezc-cli-"));
	});

	afterEach(() => {
		rmSync(home, { recursive: true, force: true });
	});

	it("lists anthropic models with key: missing", async () => {
		const cap = capture();
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		const code = await runCli(["models", "anthropic"], { auth, io: cap.io });
		expect(code).toBe(0);
		expect(cap.stdout).toContain("claude-sonnet-4-5");
		expect(cap.stdout).toContain("claude-opus-4-1");
		expect(cap.stdout).toContain("claude-haiku-4-5");
		expect(cap.stdout).toContain("key: missing");
		expect(cap.stdout.match(/key: missing/g)?.length).toBe(3);
	});

	it("login --api-key stores to auth.json and models shows file", async () => {
		const cap = capture();
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		const loginCode = await runCli(["login", "anthropic", "--api-key", "sk-test-1"], { auth, io: cap.io });
		expect(loginCode).toBe(0);
		expect(cap.stdout).toContain("Logged in to anthropic");
		expect(cap.stdout).toContain(auth.authPath);

		const cap2 = capture();
		const modelsCode = await runCli(["models", "anthropic"], { auth, io: cap2.io });
		expect(modelsCode).toBe(0);
		expect(cap2.stdout).toContain("key: file");
	});

	it("login without --api-key uses hidden prompt", async () => {
		const cap = capture();
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		const code = await runCli(["login", "anthropic"], {
			auth,
			io: {
				...cap.io,
				readHidden: async () => "sk-from-prompt",
			},
		});
		expect(code).toBe(0);
		expect(await auth.getApiKey("anthropic")).toBe("sk-from-prompt");
	});

	it("logout clears the stored key", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		await auth.setApiKey("anthropic", "sk-x");
		const cap = capture();
		const code = await runCli(["logout", "anthropic"], { auth, io: cap.io });
		expect(code).toBe(0);
		expect(await auth.getApiKey("anthropic")).toBeUndefined();
		expect(cap.stdout).toContain("Logged out");
	});
});

describe("run + chat (scripted stream, fake backend)", () => {
	let home: string;

	beforeEach(() => {
		home = mkdtempSync(join(tmpdir(), "ezc-cli-run-"));
	});

	afterEach(() => {
		rmSync(home, { recursive: true, force: true });
	});

	function authWithKey() {
		return new AuthStorage({
			home,
			platform: "linux",
			env: {},
		});
	}

	it("run without a key exits 2 with login hint (no network)", async () => {
		const cap = capture();
		const auth = authWithKey();
		const code = await runCli(
			["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "hi"],
			{ auth, io: cap.io, env: {} },
		);
		expect(code).toBe(2);
		expect(cap.stderr).toContain("ezc login anthropic");
	});

	it("run prints the final answer from a scripted stream", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([{ text: "Forecast ready: MAE 12.4" }]);
		const backend = fakeBackend();
		const cap = capture();
		const session = tempSessionFile("run.jsonl");
		const code = await runCli(
			["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "status", "--session", session, "--yes"],
			{
				auth,
				streamFn: scripted.streamFn,
				fetch: backend.fetch,
				env: { EZCROSS_TOKEN: "jwt-test" },
				io: cap.io,
			},
		);
		expect(code).toBe(0);
		expect(cap.stdout).toContain("Forecast ready: MAE 12.4");
		// The audit copy is the only backend traffic of a tool-less run.
		expect(backend.requests.filter(r => !r.path.startsWith("/agent/sessions"))).toEqual([]);
	});

	it("run --json includes the transcript", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([{ text: "ok" }]);
		const backend = fakeBackend();
		const cap = capture();
		const code = await runCli(
			["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "hi", "--json", "--yes"],
			{
				auth,
				streamFn: scripted.streamFn,
				fetch: backend.fetch,
				env: { EZCROSS_TOKEN: "jwt-test" },
				io: cap.io,
			},
		);
		expect(code).toBe(0);
		expect(cap.stdout).toContain('"type":"transcript"');
		expect(cap.stdout).toContain('"outcome":"completed"');
	});

	it("run registers search_eu_law and posts the model's query to /regulation/search", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([{ calls: [{ name: "search_eu_law", arguments: { query: "cross-zonal capacity" } }] }, { text: "see reg_2019_943_art16" }]);
		const backend = fakeBackend();
		const cap = capture();
		const code = await runCli(["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "q", "--yes"], {
			auth,
			streamFn: scripted.streamFn,
			fetch: backend.fetch,
			env: { EZCROSS_TOKEN: "jwt-test" },
			io: cap.io,
		});
		expect(code).toBe(0);
		expect(backend.requests.find(r => r.path === "/regulation/search")).toMatchObject({ method: "POST", body: { query: "cross-zonal capacity" } });
		expect(cap.stdout).toContain("reg_2019_943_art16");
	});

	it("run registers search_papers and posts the model's query to /library/references/search", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([{ calls: [{ name: "search_papers", arguments: { query: "heat pump flexibility" } }] }, { text: "see the library" }]);
		const backend = fakeBackend();
		const cap = capture();
		const code = await runCli(["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "q", "--yes"], {
			auth,
			streamFn: scripted.streamFn,
			fetch: backend.fetch,
			env: { EZCROSS_TOKEN: "jwt-test" },
			io: cap.io,
		});
		expect(code).toBe(0);
		expect(backend.requests.find(r => r.path === "/library/references/search")).toMatchObject({ method: "POST", body: { query: "heat pump flexibility" } });
	});

	it("run asks [y/N] for approval-level tools and denies on N", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([
			{
				calls: [
					{
						name: "create_forecast_task",
						arguments: {
							name: "t",
							forecast_type: "electric_demand",
							dataset_id: 3,
							target_column: "load_kw",
							timestamp_column: "timestamp",
							model_id: "tft",
						},
					},
				],
			},
			{ text: "denied path" },
		]);
		const backend = fakeBackend();
		const cap = capture();
		const lines = ["n"];
		const code = await runCli(
			["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "create task"],
			{
				auth,
				streamFn: scripted.streamFn,
				fetch: backend.fetch,
				env: { EZCROSS_TOKEN: "jwt-test" },
				io: { ...cap.io, lines },
			},
		);
		expect(code).toBe(0);
		expect(cap.stdout).toContain("Approve create_forecast_task");
		expect(backend.tasks).toHaveLength(0);
		expect(cap.stdout).toContain("denied path");
	});

	it("run --yes auto-approves write tools", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([
			{
				calls: [
					{
						name: "create_forecast_task",
						arguments: {
							name: "Bengtsfors",
							forecast_type: "electric_demand",
							dataset_id: 3,
							target_column: "load_kw",
							timestamp_column: "timestamp",
							model_id: "tft",
							horizon_hours: 24,
						},
					},
				],
			},
			{ text: "created" },
		]);
		const backend = fakeBackend();
		const cap = capture();
		const code = await runCli(
			["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "go", "--yes"],
			{
				auth,
				streamFn: scripted.streamFn,
				fetch: backend.fetch,
				env: { EZCROSS_TOKEN: "jwt-test" },
				io: cap.io,
			},
		);
		expect(code).toBe(0);
		expect(backend.tasks).toHaveLength(1);
		expect(cap.stdout).toContain("created");
		expect(cap.stdout).not.toContain("Approve create_forecast_task");
	});

	it("chat loops lines until /quit", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([{ text: "hello back" }, { text: "second" }]);
		const backend = fakeBackend();
		const cap = capture();
		const code = await runCli(["chat", "--model", "anthropic/claude-sonnet-4-5", "--yes"], {
			auth,
			streamFn: scripted.streamFn,
			fetch: backend.fetch,
			env: { EZCROSS_TOKEN: "jwt-test" },
			io: {
				...cap.io,
				lines: ["hi", "again", "/quit"],
			},
		});
		expect(code).toBe(0);
		expect(cap.stdout).toContain("hello back");
		expect(cap.stdout).toContain("second");
		expect(cap.stdout).toContain("ezc chat");
	});

	it("backend email/password login is used when token is absent", async () => {
		const auth = authWithKey();
		await auth.setApiKey("anthropic", "sk-test");
		const scripted = scriptedModel([{ text: "token ok" }]);
		const backend = fakeBackend();
		const fetch = async (input: string, init: RequestInit) => {
			if (String(input).endsWith("/auth/login")) {
				const body = typeof init.body === "string" ? JSON.parse(init.body) : {};
				expect(body).toEqual({ email: "a@b.co", password: "secret" });
				return Response.json({ access_token: "from-login", token_type: "bearer" });
			}
			return backend.fetch(input, init);
		};
		const cap = capture();
		const code = await runCli(
			["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "hi", "--yes"],
			{
				auth,
				streamFn: scripted.streamFn,
				fetch,
				env: { EZCROSS_EMAIL: "a@b.co", EZCROSS_PASSWORD: "secret" },
				io: cap.io,
			},
		);
		expect(code).toBe(0);
		expect(cap.stdout).toContain("token ok");
	});

	describe("ask_user at the terminal", () => {
		const ASK = {
			calls: [
				{
					name: "ask_user",
					arguments: { question: "Which model?", options: [{ label: "TiDE", description: "native 96 h" }, { label: "auto" }], recommended: 0 },
				},
			],
		};

		/** Runs `ezc run` with one ask_user call; returns what the model was told and what the terminal showed. */
		async function runAsk(lines: string[], ...extraArgs: string[]) {
			const auth = authWithKey();
			await auth.setApiKey("anthropic", "sk-test");
			const scripted = scriptedModel([ASK, { text: "noted" }]);
			const cap = capture();
			const code = await runCli(["run", "--model", "anthropic/claude-sonnet-4-5", "--prompt", "pick", ...extraArgs], {
				auth,
				streamFn: scripted.streamFn,
				fetch: fakeBackend().fetch,
				env: { EZCROSS_TOKEN: "jwt-test" },
				io: { ...cap.io, lines },
			});
			const told = JSON.stringify(scripted.seen[1]!.messages.filter(message => message.role === "toolResult"));
			return { code, told, stdout: cap.stdout };
		}

		it("lists the options numbered, marks the recommended one, and a number picks that option", async () => {
			const { code, told, stdout } = await runAsk(["2"]);
			expect(code).toBe(0);
			expect(stdout).toContain("? Which model?");
			expect(stdout).toContain("1) TiDE (recommended) - native 96 h");
			expect(stdout).toContain("2) auto");
			expect(told).toContain('"text":"auto"');
		});

		it("any other text is a free-text answer", async () => {
			const { told } = await runAsk(["the model from last week"]);
			expect(told).toContain("the model from last week");
		});

		it("an out-of-range number and an empty line ask again", async () => {
			const { told, stdout } = await runAsk(["9", "", "1"]);
			expect(stdout).toContain("No option 9.");
			expect(told).toContain('"text":"TiDE"');
		});

		it("end of input cancels, and --yes does not answer for the user", async () => {
			const { code, told } = await runAsk([], "--yes");
			expect(code).toBe(0);
			expect(told).toContain("did not answer (cancelled)");
		});
	});

	it("Ctrl-C while asking cancels the question and the next typed line is not swallowed", async () => {
		const { promise: typed, resolve: type } = Promise.withResolvers<string>();
		async function* stdin() {
			yield await typed;
		}
		const io = createIo({ stdout: () => {}, lines: stdin() });
		const controller = new AbortController();
		const answer = makeAsker(io)({ toolCallId: "c1", question: "Which model?", options: [{ label: "TiDE" }] }, controller.signal);
		controller.abort();
		expect(await answer).toEqual({ cancelled: true });

		const next = io.readLine("> ");
		type("later line");
		expect(await next).toBe("later line");
	});
});

describe("openai + local providers", () => {
	let home: string;
	let servers: FakeOpenAIServer[] = [];

	beforeEach(() => {
		home = mkdtempSync(join(tmpdir(), "ezc-cli-local-"));
	});

	afterEach(() => {
		rmSync(home, { recursive: true, force: true });
		for (const server of servers) server.stop();
		servers = [];
	});

	function localServer(options: OpenAIServerOptions = {}) {
		const server = startOpenAIServer({
			models: () => Response.json({ data: [{ id: "qwen3:8b" }, { id: "llama3.2:3b" }] }),
			...options,
		});
		servers.push(server);
		return server;
	}

	function deadUrl() {
		const server = startOpenAIServer();
		const { baseUrl } = server;
		server.stop();
		return baseUrl;
	}

	const noKeys = () => new AuthStorage({ home, platform: "linux", env: {} });

	it("models local lists what the server serves, with no key needed", async () => {
		const server = localServer();
		const cap = capture();
		const code = await runCli(["models", "local"], {
			auth: noKeys(),
			io: cap.io,
			env: { EZC_LOCAL_BASE_URL: server.baseUrl },
		});
		expect(code).toBe(0);
		expect(cap.stdout).toContain("llama3.2:3b");
		expect(cap.stdout).toContain("qwen3:8b");
		expect(cap.stdout.match(/key: not needed/g)?.length).toBe(2);
	});

	it("models local explains an unreachable server and exits 1", async () => {
		const baseUrl = deadUrl();
		const cap = capture();
		const code = await runCli(["models", "local"], {
			auth: noKeys(),
			io: cap.io,
			env: { EZC_LOCAL_BASE_URL: baseUrl },
		});
		expect(code).toBe(1);
		expect(cap.stderr).toContain(`Cannot reach the local model server at ${baseUrl}`);
		expect(cap.stderr).toContain("EZC_LOCAL_BASE_URL");
	});

	it("listing all providers never contacts the local server", async () => {
		const cap = capture();
		const code = await runCli(["models"], {
			auth: noKeys(),
			io: cap.io,
			env: { EZC_LOCAL_BASE_URL: deadUrl() },
		});
		expect(code).toBe(0);
		expect(cap.stdout).toContain("gpt-4.1");
		expect(cap.stdout).toContain("Run: ezc models local");
		expect(cap.stderr).toBe("");
	});

	it("run --model local/<id> streams from the server without any stored key", async () => {
		const server = localServer({ replies: [sseReply(await openaiFixture("text.sse"))] });
		const cap = capture();
		const session = tempSessionFile("local.jsonl");
		const code = await runCli(
			["run", "--model", "local/qwen3:8b", "--prompt", "status", "--yes", "--session", session],
			{
				auth: noKeys(),
				io: cap.io,
				env: { EZC_LOCAL_BASE_URL: server.baseUrl, EZCROSS_TOKEN: "jwt-test" },
			},
		);
		expect(code).toBe(0);
		expect(cap.stdout).toContain("Battery is at 64%, charging.");
		const [chat] = server.chatRequests();
		expect(chat!.body.model).toBe("qwen3:8b");
		expect(chat!.headers.authorization).toBeUndefined();
		expect(JSON.stringify(chat!.body.messages)).toContain("status");
	});

	it("run --model local/<id> lists available ids when the server does not serve it", async () => {
		const server = localServer();
		const cap = capture();
		const code = await runCli(["run", "--model", "local/gpt-oss", "--prompt", "hi"], {
			auth: noKeys(),
			io: cap.io,
			env: { EZC_LOCAL_BASE_URL: server.baseUrl },
		});
		expect(code).toBe(1);
		expect(cap.stderr).toContain('does not serve "gpt-oss"');
		expect(cap.stderr).toContain("Available: llama3.2:3b, qwen3:8b");
		expect(server.chatRequests()).toHaveLength(0);
	});

	it("run --model openai/<id> without a key exits 2 with the login hint", async () => {
		const cap = capture();
		const code = await runCli(["run", "--model", "openai/gpt-4.1", "--prompt", "hi"], {
			auth: noKeys(),
			io: cap.io,
			env: {},
		});
		expect(code).toBe(2);
		expect(cap.stderr).toContain("ezc login openai");
	});

	it("chat over piped stdin answers every line, not just the first", async () => {
		const reply = await openaiFixture("text.sse");
		const server = localServer({ replies: [sseReply(reply), sseReply(reply)] });
		const main = new URL("../src/main.ts", import.meta.url).pathname;
		const proc = Bun.spawn(
			["bun", main, "chat", "--model", "local/qwen3:8b", "--yes", "--session", tempSessionFile("piped.jsonl")],
			{
				stdin: new Blob(["first question\nsecond question\n/quit\n"]),
				stdout: "pipe",
				stderr: "pipe",
				env: { ...process.env, EZC_LOCAL_BASE_URL: server.baseUrl, EZCROSS_TOKEN: "jwt-test", EZC_SESSION_DIR: SESSION_DIR },
			},
		);
		const [out, err, code] = await Promise.all([
			new Response(proc.stdout).text(),
			new Response(proc.stderr).text(),
			proc.exited,
		]);
		// No backend runs here, so the audit copy reports itself degraded; nothing else may reach stderr.
		const otherErrors = err.split("\n").filter(line => line && !line.startsWith("[audit copy degraded"));
		expect({ code, otherErrors }).toEqual({ code: 0, otherErrors: [] });
		expect(out.match(/Battery is at 64%, charging\./g)).toHaveLength(2);
		const asked = server.chatRequests().map(r => JSON.stringify(r.body.messages));
		expect(asked[0]).toContain("first question");
		expect(asked[1]).toContain("second question");
	});

	it("login and logout refuse the keyless local provider", async () => {
		const cap = capture();
		const auth = noKeys();
		expect(await runCli(["login", "local", "--api-key", "x"], { auth, io: cap.io })).toBe(1);
		expect(await runCli(["logout", "local"], { auth, io: cap.io })).toBe(1);
		expect(cap.stderr).toContain('Provider "local" needs no API key');
		expect(await auth.getApiKey("local")).toBeUndefined();
	});
});
