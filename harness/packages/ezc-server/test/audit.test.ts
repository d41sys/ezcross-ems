import { afterEach, describe, expect, it } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { Type } from "@sinclair/typebox";
import { defineTool, fakeBackend } from "@ezcross/ezc-harness";
import type { HostFrame } from "@ezcross/ezc-wire";
import { createDefaultSessionFactory } from "../src/default-session.ts";
import { bootTestServer, tempDir, TestClient, type TestServerHandle } from "./helpers.ts";

const servers: TestServerHandle[] = [];

afterEach(() => {
	while (servers.length) servers.pop()?.stop();
});

function isOutcome(f: HostFrame): boolean {
	return f.t === "outcome";
}

/** The default (production) factory against the in-memory backend, with the scripted model. */
async function bootAudited(options: { tokens?: string[] } = {}) {
	const backend = fakeBackend();
	const tokens = [...(options.tokens ?? ["jwt-1"])];
	const server = await bootTestServer({
		steps: [{ text: "first" }, { text: "second" }, { text: "third" }],
		redeemTicket: async () => ({ userId: "42", email: "u42@test.local", token: tokens.shift() ?? "jwt-last" }),
		// Looked up per call so a test can swap `backend.fetch` after boot.
		sessionFactory: createDefaultSessionFactory({
			backendUrl: "http://backend.test",
			serverSecret: "shared-secret",
			fetchImpl: (input, init) => backend.fetch(input, init),
		}),
	});
	servers.push(server);
	return { backend, server };
}

function auditPosts(backend: ReturnType<typeof fakeBackend>) {
	return backend.requests.filter(r => r.method === "POST" && r.path === `/agent/sessions/${[...backend.audit.keys()][0]}/entries`);
}

describe("ezc-server audit copy", () => {
	it("a returning user's reconnect refreshes the JWT the audit copy uses", async () => {
		const { backend, server } = await bootAudited({ tokens: ["jwt-1", "jwt-2"] });

		const first = await TestClient.connect(server.url);
		first.hello("t1");
		await first.expect("welcome");
		first.send({ t: "prompt", text: "one" });
		await first.collectUntil(isOutcome);
		const before = backend.requests.filter(r => r.path.endsWith("/entries"));
		expect(before.length).toBeGreaterThan(0);
		expect(new Set(before.map(r => r.authorization))).toEqual(new Set(["Bearer jwt-1"]));
		first.close();

		// Same user, new ticket → new JWT; the live session keeps running with the refreshed one.
		const second = await TestClient.connect(server.url);
		second.hello("t2");
		await second.expect("welcome");
		second.send({ t: "prompt", text: "two" });
		await second.collectUntil(isOutcome);
		const all = backend.requests.filter(r => r.path.endsWith("/entries"));
		expect(all.at(-1)?.authorization).toBe("Bearer jwt-2");
		expect(server.sessionCount()).toBe(1);

		const sessionId = [...backend.audit.keys()][0]!;
		expect(sessionId.startsWith("42-")).toBe(true);
		const seqs = backend.audit.get(sessionId)!.map(e => e.seq);
		expect(seqs).toEqual(Array.from({ length: seqs.length }, (_, i) => i + 1));
		expect(auditPosts(backend).length).toBeGreaterThanOrEqual(2);
		second.close();
	});

	it("a restarted server resumes the user's session file and sends only what the backend lacks", async () => {
		const backend = fakeBackend();
		const sessionDir = tempDir();
		const run = async (text: string) => {
			const server = await bootTestServer({
				sessionDir,
				steps: [{ text: `reply to ${text}` }],
				redeemTicket: async () => ({ userId: "42", email: "u42@test.local", token: "jwt-1" }),
				sessionFactory: ctx =>
					createDefaultSessionFactory({ backendUrl: "http://backend.test", fetchImpl: backend.fetch })(ctx),
			});
			const client = await TestClient.connect(server.url);
			client.hello("t");
			await client.expect("welcome");
			client.send({ t: "prompt", text });
			await client.collectUntil(isOutcome);
			client.close();
			server.stop();
		};

		await run("one");
		const afterFirst = backend.audit.get([...backend.audit.keys()][0]!)!.length;
		await run("two");

		expect(backend.audit.size).toBe(1); // resumed, not a second session
		const rows = backend.audit.get([...backend.audit.keys()][0]!)!;
		expect(rows.length).toBeGreaterThan(afterFirst);
		expect(rows.map(r => r.seq)).toEqual(Array.from({ length: rows.length }, (_, i) => i + 1));
		const files = readdirSync(join(sessionDir, "42"));
		expect(files).toHaveLength(1);
		const lines = readFileSync(join(sessionDir, "42", files[0]!), "utf8").trim().split("\n");
		expect(lines.length - 1).toBe(rows.length); // header + one line per audited entry
	});

	it("tells the user with a warning notice (source audit) when the copy degrades", async () => {
		const { backend, server } = await bootAudited();
		backend.fetch = async () => new Response(JSON.stringify({ detail: "down" }), { status: 503 });
		const client = await TestClient.connect(server.url);
		client.hello("t");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "hi" });
		const frames = await client.collectUntil(isOutcome);
		const notices = frames.filter(
			(f): f is Extract<HostFrame, { t: "event" }> => f.t === "event" && f.event.type === "notice" && f.event.source === "audit",
		);
		expect(notices).toHaveLength(1);
		const notice = notices[0]!.event;
		expect(notice.type === "notice" && notice.level).toBe("warning");
		expect(notice.type === "notice" && notice.message).toContain("Audit copy degraded");
		client.close();
	});

	it("sends the shared secret with appends so the backend can mark origin=server", async () => {
		const { backend, server } = await bootAudited();
		const seen: Array<string | null> = [];
		const spy = backend.fetch;
		backend.fetch = async (input, init) => {
			if (input.endsWith("/entries")) seen.push(new Headers(init.headers).get("x-ezc-server-secret"));
			return spy(input, init);
		};
		const client = await TestClient.connect(server.url);
		client.hello("t");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "hi" });
		await client.collectUntil(isOutcome);
		expect(seen.length).toBeGreaterThan(0);
		expect(new Set(seen)).toEqual(new Set(["shared-secret"]));
		client.close();
	});

	it("records the approver as user:<id>, not the email", async () => {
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
		const server = await bootTestServer({
			withApproval: true,
			tools: [risky],
			steps: [{ calls: [{ name: "risky_write", arguments: { value: "x" } }] }, { text: "done" }],
			redeemTicket: async () => ({ userId: "42", email: "u42@test.local", token: "jwt" }),
		});
		servers.push(server);
		const client = await TestClient.connect(server.url);
		client.hello("t");
		await client.expect("welcome");
		client.send({ t: "prompt", text: "write" });
		const until = await client.collectUntil(f => f.t === "approval-request");
		const request = until.find(f => f.t === "approval-request");
		if (request?.t !== "approval-request") throw new Error("no approval request");
		client.send({ t: "approve", id: request.id });
		await client.collectUntil(isOutcome);

		const file = join(server.sessionDir, "42", readdirSync(join(server.sessionDir, "42"))[0]!);
		const log = readFileSync(file, "utf8");
		expect(log).toContain('"approver":"user:42"');
		expect(log).not.toContain("u42@test.local");
		client.close();
	});
});
