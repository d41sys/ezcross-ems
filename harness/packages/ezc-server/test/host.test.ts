import { afterEach, describe, expect, it } from "bun:test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Type } from "@sinclair/typebox";
import { defineTool } from "@ezcross/ezc-harness";
import type { HostFrame } from "@ezcross/ezc-wire";
import { loadConfig } from "../src/config.ts";
import { createRedeemTicket } from "../src/redeem.ts";
import { bootTestServer, freePort, tempDir, TestClient, WIRE_PROTO, type TestServerHandle } from "./helpers.ts";
import { startServer } from "../src/index.ts";

const servers: TestServerHandle[] = [];

afterEach(() => {
	while (servers.length) {
		servers.pop()?.stop();
	}
});

async function boot(...args: Parameters<typeof bootTestServer>) {
	const s = await bootTestServer(...args);
	servers.push(s);
	return s;
}

function isOutcome(f: HostFrame): boolean {
	return f.t === "outcome";
}

function isApproval(f: HostFrame): boolean {
	return f.t === "approval-request";
}

const risky = defineTool({
	name: "risky_write",
	label: "Risky",
	description: "needs approve",
	level: "simulate",
	replay: "never",
	parameters: Type.Object({ value: Type.String() }),
	async run({ value }) {
		return { outcome: "ok", data: { wrote: value } };
	},
});

describe("ezc-server host", () => {
	it("handshake: hello + ticket → welcome", async () => {
		const server = await boot();
		const client = await TestClient.connect(server.url);
		client.hello("tkt-1", WIRE_PROTO, "drawer");
		const welcome = await client.expect("welcome");
		expect(welcome.t).toBe("welcome");
		if (welcome.t === "welcome") {
			expect(welcome.proto).toBe(WIRE_PROTO);
			expect(welcome.sessionId).toBeTruthy();
			expect(welcome.state?.sessionName).toBe("drawer");
		}
		client.close();
	});

	it("starts a new chat when the last one can not be read at all", async () => {
		const sessionDir = tempDir();
		mkdirSync(join(sessionDir, "lost"));
		writeFileSync(join(sessionDir, "lost", "1-empty.jsonl"), "");
		const server = await boot({ sessionDir });
		const client = await TestClient.connect(server.url);
		const { snapshot } = await client.join("u:lost");
		expect(snapshot.t).toBe("snapshot");
		client.close();
	});

	it("prompt streams message frames and outcome", async () => {
		const server = await boot({ steps: [{ text: "forecast ready" }] });
		const client = await TestClient.connect(server.url);
		client.hello("tkt-prompt");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "run M1" });
		const frames = await client.collectUntil(isOutcome);
		expect(frames.map(f => f.t)).toContain("event");
		expect(frames.map(f => f.t)).toContain("outcome");
		const events = frames.filter(f => f.t === "event").map(f => (f.t === "event" ? f.event.type : ""));
		expect(events).toContain("agent_start");
		expect(events).toContain("message_end");
		expect(events).toContain("agent_end");
		const outcome = frames.find(isOutcome);
		expect(outcome && outcome.t === "outcome" && outcome.outcome).toBe("completed");
		client.close();
	});

	it("approval round-trip: approve lets the tool run", async () => {
		const server = await boot({
			withApproval: true,
			tools: [risky],
			steps: [
				{ calls: [{ name: "risky_write", arguments: { value: "x" } }] },
				{ text: "done after write" },
			],
		});
		const client = await TestClient.connect(server.url);
		client.hello("tkt-appr");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "write please" });
		const untilApproval = await client.collectUntil(isApproval);
		const approval = untilApproval.find(isApproval);
		expect(approval?.t).toBe("approval-request");
		if (approval?.t !== "approval-request") throw new Error("missing approval");
		client.send({ t: "approve", id: approval.id });
		const rest = await client.collectUntil(isOutcome);
		const outcome = rest.find(isOutcome);
		expect(outcome && outcome.t === "outcome" && outcome.outcome).toBe("completed");
		const toolEnds = [...untilApproval, ...rest].filter(
			f => f.t === "event" && f.event.type === "tool_execution_end",
		);
		expect(toolEnds.length).toBeGreaterThan(0);
		client.close();
	});

	it("approval deny blocks the tool and still settles", async () => {
		const server = await boot({
			withApproval: true,
			tools: [risky],
			steps: [
				{ calls: [{ name: "risky_write", arguments: { value: "nope" } }] },
				{ text: "declined path" },
			],
		});
		const client = await TestClient.connect(server.url);
		client.hello("tkt-deny");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "try write" });
		const untilApproval = await client.collectUntil(isApproval);
		const approval = untilApproval.find(isApproval);
		if (approval?.t !== "approval-request") throw new Error("missing approval");
		client.send({ t: "deny", id: approval.id, reason: "too risky" });
		const rest = await client.collectUntil(isOutcome);
		const outcome = rest.find(isOutcome);
		expect(outcome && outcome.t === "outcome" && outcome.outcome).toBe("completed");
		client.close();
	});

	it("abort ends a long tool wait", async () => {
		const server = await boot({
			tools: [
				defineTool({
					name: "slow",
					label: "Slow",
					description: "hangs until abort",
					level: "read",
					replay: "safe",
					parameters: Type.Object({}),
					async run(_args, signal) {
						await new Promise<void>((resolve, reject) => {
							const t = setTimeout(() => resolve(), 30_000);
							signal?.addEventListener("abort", () => {
								clearTimeout(t);
								reject(new Error("aborted"));
							});
						});
						return { outcome: "ok", data: {} };
					},
				}),
			],
			steps: [{ calls: [{ name: "slow", arguments: {} }] }, { text: "should not reach" }],
		});
		const client = await TestClient.connect(server.url);
		client.hello("tkt-abort");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "go slow" });
		await client.collectUntil(f => f.t === "event" && f.event.type === "tool_execution_start", 4000);
		client.send({ t: "abort" });
		const rest = await client.collectUntil(isOutcome, 4000);
		const outcome = rest.find(isOutcome);
		expect(outcome && outcome.t === "outcome" && outcome.outcome).toBe("aborted");
		client.close();
	});

	it("invalid frame yields error and connection stays usable", async () => {
		const server = await boot({ steps: [{ text: "still ok" }] });
		const client = await TestClient.connect(server.url);
		client.hello("tkt-inv");
		await client.expect("welcome");
		client.sendRaw(JSON.stringify({ t: "not-a-frame" }));
		const err = await client.expect("error");
		expect(err.t).toBe("error");
		client.send({ t: "prompt", text: "still here" });
		const frames = await client.collectUntil(isOutcome);
		expect(frames.some(isOutcome)).toBe(true);
		client.close();
	});

	it("proto mismatch errors, sends bye, and closes the socket", async () => {
		const server = await boot();
		const client = await TestClient.connect(server.url);
		const closed = new Promise<CloseEvent>(resolve => {
			client.ws.addEventListener("close", ev => resolve(ev), { once: true });
		});
		client.hello("tkt-proto", 999);
		const err = await client.expect("error");
		expect(err.t === "error" && err.code).toBe("proto_mismatch");
		const bye = await client.expect("bye");
		expect(bye.t === "bye" && bye.reason).toBe("proto_mismatch");
		const ev = await closed;
		expect(ev.code).toBe(1002);
	});

	it("second connection attaches to the same session", async () => {
		const server = await boot();
		const a = await TestClient.connect(server.url);
		a.hello("u:shared");
		const welcomeA = await a.expect("welcome");
		const b = await TestClient.connect(server.url);
		b.hello("u:shared");
		const welcomeB = await b.expect("welcome");
		if (welcomeA.t === "welcome" && welcomeB.t === "welcome") {
			expect(welcomeA.sessionId).toBe(welcomeB.sessionId);
		}
		expect(server.sessionCount()).toBe(1);
		expect(server.connectionCount("shared")).toBe(2);

		a.send({ t: "prompt", text: "hi both" });
		const framesA = await a.collectUntil(isOutcome);
		await new Promise(r => setTimeout(r, 100));
		expect(b.all.some(f => f.t === "event")).toBe(true);
		expect(framesA.some(isOutcome)).toBe(true);
		a.close();
		b.close();
	});

	it("disconnect does not kill the running session", async () => {
		const server = await boot({
			tools: [
				defineTool({
					name: "slow",
					label: "Slow",
					description: "slow tool",
					level: "read",
					replay: "safe",
					parameters: Type.Object({}),
					async run() {
						await new Promise(r => setTimeout(r, 250));
						return { outcome: "ok", data: { ok: true } };
					},
				}),
			],
			steps: [{ calls: [{ name: "slow", arguments: {} }] }, { text: "finished offline" }],
		});
		const a = await TestClient.connect(server.url);
		a.hello("u:persist");
		await a.expect("welcome");
		a.send({ t: "prompt", text: "go" });
		await a.collectUntil(f => f.t === "event" && f.event.type === "tool_execution_start");
		a.close();
		expect(server.sessionCount()).toBe(1);
		await new Promise(r => setTimeout(r, 400));
		const b = await TestClient.connect(server.url);
		b.hello("u:persist");
		const welcome = await b.expect("welcome");
		expect(welcome.t).toBe("welcome");
		expect(server.sessionCount()).toBe(1);
		b.close();
	});

	it("EZC_MODEL=local/<id> streams from the server at EZC_LOCAL_BASE_URL", async () => {
		const seen: Array<{ model: string; auth: string | null }> = [];
		const chunk = (delta: object, finish: string | null = null) =>
			`data: ${JSON.stringify({ id: "c1", choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
		const local = Bun.serve({
			port: 0,
			hostname: "127.0.0.1",
			async fetch(req) {
				const body = (await req.json()) as { model: string };
				seen.push({ model: body.model, auth: req.headers.get("authorization") });
				const sse = chunk({ content: "local " }) + chunk({ content: "answer" }) + chunk({}, "stop") + "data: [DONE]\n\n";
				return new Response(sse, { headers: { "content-type": "text/event-stream" } });
			},
		});
		const previous = process.env.EZC_LOCAL_BASE_URL;
		process.env.EZC_LOCAL_BASE_URL = `http://127.0.0.1:${local.port}`;
		try {
			const server = startServer({
				hostname: "127.0.0.1",
				port: await freePort(),
				sessionDir: tempDir(),
				backendUrl: "http://127.0.0.1:9",
				modelRef: "local/qwen3:8b",
				devRedeem: false,
				nodeEnv: "test",
				redeemTicket: async () => ({ userId: "local-1", email: "l@test.local", token: "tok" }),
				tools: [],
			});
			servers.push({ ...server, sessionDir: "" });
			const client = await TestClient.connect(server.url);
			client.hello("tkt-local");
			await client.expect("welcome");
			client.send({ t: "prompt", text: "hi" });
			const frames = await client.collectUntil(isOutcome);
			const ended = frames.find(f => f.t === "event" && f.event.type === "message_end" && f.event.message.role === "assistant");
			const message = ended?.t === "event" && ended.event.type === "message_end" ? ended.event.message : undefined;
			expect(JSON.stringify(message?.content)).toContain("local answer");
			expect(seen).toEqual([{ model: "qwen3:8b", auth: null }]);
			client.close();
		} finally {
			if (previous === undefined) delete process.env.EZC_LOCAL_BASE_URL;
			else process.env.EZC_LOCAL_BASE_URL = previous;
			local.stop(true);
		}
	});
});

describe("config + redeem", () => {
	it("refuses EZC_DEV_REDEEM in production", () => {
		expect(() =>
			loadConfig({
				EZC_DEV_REDEEM: "1",
				NODE_ENV: "production",
				EZC_PORT: "8787",
			}),
		).toThrow(/production/);
	});

	it("default redeem posts to backend with secret header", async () => {
		const calls: Array<{ url: string; headers: Record<string, string> }> = [];
		const redeem = createRedeemTicket({
			backendUrl: "http://backend.test",
			serverSecret: "sekrit",
			devRedeem: false,
			fetchImpl: (async (url, init) => {
				calls.push({
					url: String(url),
					headers: (init?.headers ?? {}) as Record<string, string>,
				});
				return new Response(JSON.stringify({ user_id: 42, email: "a@b.c", access_token: "jwt" }), {
					status: 200,
				});
			}) as typeof fetch,
		});
		const id = await redeem("ticket-1");
		expect(id.userId).toBe("42");
		expect(id.token).toBe("jwt");
		expect(calls[0]?.url).toContain("/api/v1/agent/ws-ticket/ticket-1/redeem");
		expect(calls[0]?.headers["X-EZC-Server-Secret"]).toBe("sekrit");
	});
});
