import { afterEach, describe, expect, it } from "bun:test";
import { dirname, isAbsolute, relative, resolve, sep } from "node:path";
import { AgentSession, type AgentSessionEvent } from "@ezcross/ezc-harness";
import type { HostFrame } from "@ezcross/ezc-wire";
import { loadConfig, parseModelRef } from "../src/config.ts";
import { createRedeemTicket, DEV_TOKEN, TicketRedeemError } from "../src/redeem.ts";
import { SessionHub } from "../src/session-hub.ts";
import { UserSession } from "../src/user-session.ts";
import { startServer } from "../src/index.ts";
import {
	bootTestServer,
	freePort,
	scriptedStream,
	tempDir,
	TEST_MODEL,
	TestClient,
	WIRE_PROTO,
	type TestServerHandle,
} from "./helpers.ts";

const servers: TestServerHandle[] = [];
const clients: TestClient[] = [];

afterEach(() => {
	while (clients.length) clients.pop()?.close();
	while (servers.length) servers.pop()?.stop();
});

function deferred<T = void>() {
	const { promise, resolve, reject } = Promise.withResolvers<T>();
	return { promise, resolve, reject };
}

function waitForClose(client: TestClient, timeoutMs = 4000): Promise<CloseEvent> {
	return new Promise<CloseEvent>((resolveClose, reject) => {
		if (client.ws.readyState === WebSocket.CLOSED) {
			reject(new Error("WebSocket already closed before listener attached"));
			return;
		}
		const timer = setTimeout(() => reject(new Error("timeout waiting for WebSocket close")), timeoutMs);
		client.ws.addEventListener(
			"close",
			ev => {
				clearTimeout(timer);
				resolveClose(ev);
			},
			{ once: true },
		);
	});
}

describe("SessionHub path safety & concurrency", () => {
	it("rejects empty or whitespace-only userId and sessionDir", () => {
		const root = tempDir();
		expect(() => SessionHub.planSession(root, "", false)).toThrow(/userId/i);
		expect(() => SessionHub.planSession(root, "   \t\n ", false)).toThrow(/userId/i);
		expect(() => SessionHub.planSession("", "user-1", false)).toThrow(/sessionDir/i);
		expect(() => SessionHub.planSession("   ", "user-1", false)).toThrow(/sessionDir/i);
	});

	it("keeps dot-only, leading-dot, and traversal userIds strictly inside a direct child of sessionDir", () => {
		const root = tempDir();
		const resolvedRoot = resolve(root);
		const adversarial = [
			".",
			"..",
			"...",
			"../escape",
			"../../etc/passwd",
			".hidden",
			"..\\windows",
			"foo/bar/baz",
			"user\0null",
			" .. ",
		];

		for (const userId of adversarial) {
			const plan = SessionHub.planSession(root, userId, true);
			const userDir = dirname(plan.sessionFile);
			const rel = relative(resolvedRoot, userDir);
			expect(rel.length).toBeGreaterThan(0);
			expect(rel).not.toBe(".");
			expect(rel).not.toBe("..");
			expect(rel.startsWith(`..${sep}`)).toBe(false);
			expect(isAbsolute(rel)).toBe(false);
			expect(rel.includes(sep)).toBe(false);
			expect(userDir).not.toBe(resolvedRoot);
		}
	});

	it("preserves clean directory names for normal userIds", () => {
		const root = tempDir();
		const resolvedRoot = resolve(root);
		for (const userId of ["42", "user-1", "alice.smith"]) {
			const plan = SessionHub.planSession(root, userId, true);
			expect(dirname(plan.sessionFile)).toBe(resolve(resolvedRoot, userId));
		}
	});

	it("refreshes credentials when concurrent callers join an in-flight getOrCreate", async () => {
		const gate = deferred<void>();
		let factoryCalls = 0;
		const hub = new SessionHub({
			sessionDir: tempDir(),
			model: TEST_MODEL,
			streamFn: scriptedStream([{ text: "ok" }]),
			sessionFactory: async ctx => {
				factoryCalls += 1;
				await gate.promise;
				return AgentSession.create({
					model: ctx.model,
					streamFn: ctx.streamFn,
					tools: [],
					extensions: [],
					approver: ctx.approver,
					asker: ctx.asker,
					sessionFile: ctx.sessionFile,
					sessionId: ctx.sessionId,
				});
			},
		});

		const firstInput = { userId: "42", email: "old@test.local", token: "tok-1" };
		const secondInput = { userId: "42", email: "mid@test.local", token: "tok-2" };
		const thirdInput = { userId: "42", email: "new@test.local", token: "tok-3" };

		const p1 = hub.getOrCreate(firstInput);
		const p2 = hub.getOrCreate(secondInput);
		const p3 = hub.getOrCreate(thirdInput);
		gate.resolve();

		const [s1, s2, s3] = await Promise.all([p1, p2, p3]);
		expect(factoryCalls).toBe(1);
		expect(s1).toBe(s2);
		expect(s2).toBe(s3);
		expect(s1.identity.token).toBe("tok-3");
		expect(s1.identity.email).toBe("new@test.local");
		// Caller input object is not mutated by hub credential refreshes.
		expect(firstInput.token).toBe("tok-1");
		expect(firstInput.email).toBe("old@test.local");
		hub.closeAll();
	});

	it("closeAll disposes active sessions and prevents in-flight creations from leaking", async () => {
		const gate = deferred<void>();
		const hub = new SessionHub({
			sessionDir: tempDir(),
			model: TEST_MODEL,
			streamFn: scriptedStream([{ text: "ok" }]),
			sessionFactory: async ctx => {
				await gate.promise;
				return AgentSession.create({
					model: ctx.model,
					streamFn: ctx.streamFn,
					tools: [],
					extensions: [],
					approver: ctx.approver,
					asker: ctx.asker,
					sessionFile: ctx.sessionFile,
					sessionId: ctx.sessionId,
				});
			},
		});

		const pending = hub.getOrCreate({ userId: "closing-user", email: "c@test.local", token: "tok" });
		hub.closeAll();
		gate.resolve();
		await expect(pending).rejects.toThrow(/closed/i);
		expect(hub.sessionCount()).toBe(0);
	});

	it("closeAll rejects both the initiator and concurrent joiners of an in-flight getOrCreate and disposes once", async () => {
		const gate = deferred<void>();
		let closeCalls = 0;
		const hub = new SessionHub({
			sessionDir: tempDir(),
			model: TEST_MODEL,
			streamFn: scriptedStream([{ text: "ok" }]),
			sessionFactory: async ctx => {
				await gate.promise;
				const session = await AgentSession.create({
					model: ctx.model,
					streamFn: ctx.streamFn,
					tools: [],
					extensions: [],
					approver: ctx.approver,
					asker: ctx.asker,
					sessionFile: ctx.sessionFile,
					sessionId: ctx.sessionId,
				});
				const origClose = session.close.bind(session);
				session.close = async () => {
					closeCalls += 1;
					return origClose();
				};
				return session;
			},
		});

		const first = hub.getOrCreate({ userId: "concurrent-close", email: "a@test.local", token: "tok-1" });
		const second = hub.getOrCreate({ userId: "concurrent-close", email: "b@test.local", token: "tok-2" });
		hub.closeAll();
		gate.resolve();

		const [r1, r2] = await Promise.allSettled([first, second]);
		expect(r1.status).toBe("rejected");
		expect(r2.status).toBe("rejected");
		if (r1.status === "rejected") expect(String(r1.reason)).toContain("SessionHub is closed");
		if (r2.status === "rejected") expect(String(r2.reason)).toContain("SessionHub is closed");
		expect(closeCalls).toBe(1);
		expect(hub.sessionCount()).toBe(0);
	});
});

describe("host handshake state machine & DoS protection", () => {
	it("rejects duplicate concurrent hello and premature frames while authenticating", async () => {
		const redeemGate = deferred<void>();
		let redeemCalls = 0;
		const server = await bootTestServer({
			redeemTicket: async ticket => {
				redeemCalls += 1;
				await redeemGate.promise;
				return { userId: "race-user", email: "race@test.local", token: `tok-${ticket}` };
			},
		});
		servers.push(server);

		const client = await TestClient.connect(server.url);
		clients.push(client);

		client.hello("tkt-1");
		client.hello("tkt-2");
		client.send({ t: "prompt", text: "too early" });

		const err1 = await client.next();
		const err2 = await client.next();
		expect(err1).toMatchObject({ t: "error", code: "hello_in_progress" });
		expect(err2).toMatchObject({ t: "error", code: "hello_in_progress" });
		expect(redeemCalls).toBe(1);

		redeemGate.resolve();
		const welcome = await client.next();
		const snapshot = await client.next();
		expect(welcome.t).toBe("welcome");
		expect(snapshot.t).toBe("snapshot");
		expect(server.connectionCount("race-user")).toBe(1);
	});

	it("does not attach a zombie socket when client disconnects mid-redeem", async () => {
		const redeemStarted = deferred<void>();
		const redeemGate = deferred<void>();
		let factoryCalls = 0;
		const server = await bootTestServer({
			redeemTicket: async () => {
				redeemStarted.resolve();
				await redeemGate.promise;
				return { userId: "ghost-redeem", email: "g@test.local", token: "tok" };
			},
			sessionFactory: async ctx => {
				factoryCalls += 1;
				return AgentSession.create({
					model: ctx.model,
					streamFn: ctx.streamFn,
					tools: [],
					extensions: [],
					approver: ctx.approver,
					asker: ctx.asker,
					sessionFile: ctx.sessionFile,
					sessionId: ctx.sessionId,
				});
			},
		});
		servers.push(server);

		const client = await TestClient.connect(server.url);
		const closed = waitForClose(client);
		client.hello("tkt-ghost");
		await redeemStarted.promise;

		client.close();
		await closed;
		// Let server close handler run before resolving redeem.
		await Bun.sleep(20);
		redeemGate.resolve();
		await Bun.sleep(40);

		expect(factoryCalls).toBe(0);
		expect(server.sessionCount()).toBe(0);
		expect(server.connectionCount("ghost-redeem")).toBe(0);
	});

	it("does not attach a zombie socket when client disconnects mid-getOrCreate", async () => {
		const createStarted = deferred<void>();
		const createGate = deferred<void>();
		const server = await bootTestServer({
			redeemTicket: async () => ({ userId: "ghost-create", email: "g@test.local", token: "tok" }),
			sessionFactory: async ctx => {
				createStarted.resolve();
				await createGate.promise;
				return AgentSession.create({
					model: ctx.model,
					streamFn: ctx.streamFn,
					tools: [],
					extensions: [],
					approver: ctx.approver,
					asker: ctx.asker,
					sessionFile: ctx.sessionFile,
					sessionId: ctx.sessionId,
				});
			},
		});
		servers.push(server);

		const client = await TestClient.connect(server.url);
		const closed = waitForClose(client);
		client.hello("tkt-ghost-2");
		await createStarted.promise;

		client.close();
		await closed;
		await Bun.sleep(20);
		createGate.resolve();
		await Bun.sleep(40);

		expect(server.connectionCount("ghost-create")).toBe(0);
	});

	it("closes cleanly on proto_mismatch and ignores pipelined frames after it", async () => {
		let redeemCalls = 0;
		const server = await bootTestServer({
			redeemTicket: async () => {
				redeemCalls += 1;
				return { userId: "proto-user", email: "p@test.local", token: "tok" };
			},
		});
		servers.push(server);

		const client = await TestClient.connect(server.url);
		clients.push(client);
		const closed = waitForClose(client);

		// Send bad proto followed immediately by a valid hello in the same tick.
		client.hello("tkt-bad-proto", 999);
		client.hello("tkt-should-ignore", WIRE_PROTO);

		const err = await client.next();
		const bye = await client.next();
		expect(err).toMatchObject({ t: "error", code: "proto_mismatch" });
		expect(bye).toMatchObject({ t: "bye", reason: "proto_mismatch" });

		const closeEv = await closed;
		expect(closeEv.code).toBe(1002);
		expect(redeemCalls).toBe(0);
		expect(server.connectionCount("proto-user")).toBe(0);
	});

	it("rejects blank hello.ticket with ticket_missing and allows retry", async () => {
		const server = await bootTestServer();
		servers.push(server);

		const client = await TestClient.connect(server.url);
		clients.push(client);
		client.hello("   ");
		const err = await client.next();
		expect(err).toMatchObject({ t: "error", code: "ticket_missing" });

		const { welcome } = await client.join("u:retry-ok");
		expect(welcome.t).toBe("welcome");
	});

	it("enforces maxPayloadLength and rejects invalid maxPayloadLength config", async () => {
		const badPort = await freePort();
		expect(() =>
			startServer({
				port: badPort,
				sessionDir: tempDir(),
				model: TEST_MODEL,
				streamFn: scriptedStream([{ text: "ok" }]),
				maxPayloadLength: 0,
			}),
		).toThrow(/maxPayloadLength/i);

		const server = await bootTestServer({ maxPayloadLength: 256 });
		servers.push(server);

		const client = await TestClient.connect(server.url);
		clients.push(client);
		const closed = waitForClose(client);
		client.sendRaw(JSON.stringify({ t: "hello", proto: WIRE_PROTO, ticket: "x".repeat(1024) }));

		const ev = await closed;
		expect(ev.code).toBeGreaterThanOrEqual(1000);
		expect(server.sessionCount()).toBe(0);
	});
});

function mockFetch(fn: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>): typeof fetch {
	return Object.assign(fn, { preconnect: fetch.preconnect });
}

describe("createRedeemTicket strict validation & timeout", () => {
	it("rejects blank/whitespace tickets before calling fetch", async () => {
		let fetchCalls = 0;
		const redeem = createRedeemTicket({
			backendUrl: "http://backend.test",
			serverSecret: "sekrit",
			devRedeem: false,
			fetchImpl: mockFetch(async () => {
				fetchCalls += 1;
				return new Response("{}");
			}),
		});

		for (const ticket of ["", "   ", "\t\n"]) {
			try {
				await redeem(ticket);
				throw new Error("expected failure");
			} catch (err) {
				expect(err).toBeInstanceOf(TicketRedeemError);
				expect((err as TicketRedeemError).code).toBe("ticket_missing");
				expect((err as TicketRedeemError).status).toBe(400);
			}
		}
		expect(fetchCalls).toBe(0);
	});

	it("fails closed when serverSecret is missing for non-dev redemption", async () => {
		let fetchCalls = 0;
		const fetchImpl = mockFetch(async () => {
			fetchCalls += 1;
			return new Response(JSON.stringify({ user_id: 1, email: "a@b.c", access_token: "jwt" }));
		});

		const prodRedeem = createRedeemTicket({
			backendUrl: "http://backend.test",
			serverSecret: "   ",
			devRedeem: false,
			fetchImpl,
		});
		await expect(prodRedeem("real-ticket")).rejects.toMatchObject({
			name: "TicketRedeemError",
			status: 500,
			code: "server_secret_missing",
		});

		const devRedeem = createRedeemTicket({
			backendUrl: "http://backend.test",
			serverSecret: "",
			devRedeem: true,
			fetchImpl,
		});
		expect(await devRedeem("dev")).toEqual({ userId: "dev", email: "dev@local", token: DEV_TOKEN });
		await expect(devRedeem("not-dev")).rejects.toMatchObject({
			name: "TicketRedeemError",
			status: 500,
			code: "server_secret_missing",
		});
		expect(fetchCalls).toBe(0);
	});

	it("maps non-JSON, null, primitive, array, and invalid-field payloads to ticket_redeem_malformed", async () => {
		const badBodies: Array<string> = [
			"<html><body>502 Bad Gateway</body></html>",
			"null",
			'"just-a-string"',
			"42",
			"true",
			"[]",
			JSON.stringify({ user_id: null, email: "a@b.c", access_token: "jwt" }),
			JSON.stringify({ user_id: "", email: "a@b.c", access_token: "jwt" }),
			JSON.stringify({ user_id: "   ", email: "a@b.c", access_token: "jwt" }),
			JSON.stringify({ user_id: 1.5, email: "a@b.c", access_token: "jwt" }),
			JSON.stringify({ user_id: true, email: "a@b.c", access_token: "jwt" }),
			JSON.stringify({ user_id: {}, email: "a@b.c", access_token: "jwt" }),
			JSON.stringify({ user_id: 42, email: "", access_token: "jwt" }),
			JSON.stringify({ user_id: 42, email: "   ", access_token: "jwt" }),
			JSON.stringify({ user_id: 42, email: 123, access_token: "jwt" }),
			JSON.stringify({ user_id: 42, email: "a@b.c", access_token: "" }),
			JSON.stringify({ user_id: 42, email: "a@b.c", access_token: "   " }),
			JSON.stringify({ user_id: 42, email: "a@b.c", access_token: null }),
		];

		for (const body of badBodies) {
			const redeem = createRedeemTicket({
				backendUrl: "http://backend.test",
				serverSecret: "sekrit",
				devRedeem: false,
				fetchImpl: mockFetch(async () => new Response(body, { status: 200 })),
			});
			await expect(redeem("tkt")).rejects.toMatchObject({
				name: "TicketRedeemError",
				status: 502,
				code: "ticket_redeem_malformed",
			});
		}
	});

	it("maps slow backend requests to 504 ticket_redeem_timeout", async () => {
		const redeem = createRedeemTicket({
			backendUrl: "http://backend.test",
			serverSecret: "sekrit",
			devRedeem: false,
			timeoutMs: 30,
			fetchImpl: mockFetch(async (_url, init) => {
				await new Promise<void>((_resolve, reject) => {
					const sig = init?.signal;
					if (sig?.aborted) {
						reject(sig.reason ?? new DOMException("Timed out", "TimeoutError"));
						return;
					}
					sig?.addEventListener("abort", () => {
						reject(sig.reason ?? new DOMException("Timed out", "TimeoutError"));
					});
				});
				return new Response("{}");
			}),
		});

		await expect(redeem("tkt-slow")).rejects.toMatchObject({
			name: "TicketRedeemError",
			status: 504,
			code: "ticket_redeem_timeout",
		});
	});

	it("rejects invalid timeoutMs options", () => {
		for (const timeoutMs of [0, -10, Number.NaN, Number.POSITIVE_INFINITY]) {
			expect(() =>
				createRedeemTicket({
					backendUrl: "http://backend.test",
					serverSecret: "sekrit",
					devRedeem: false,
					timeoutMs,
				}),
			).toThrow(/timeoutMs/i);
		}
	});
});

describe("config strict validation", () => {
	it("parses valid EZC_PORT values including 0 and defaults when unset or empty", () => {
		expect(loadConfig({}).port).toBe(8787);
		expect(loadConfig({ EZC_PORT: "" }).port).toBe(8787);
		expect(loadConfig({ EZC_PORT: "0" }).port).toBe(0);
		expect(loadConfig({ EZC_PORT: "65535" }).port).toBe(65535);
	});

	it("rejects invalid EZC_PORT values", () => {
		for (const bad of ["abc", "-1", "65536", "70000", "3.5", "8000abc", "   ", "NaN"]) {
			expect(() => loadConfig({ EZC_PORT: bad })).toThrow(/EZC_PORT/);
		}
	});

	it("validates EZC_BACKEND_URL scheme and syntax", () => {
		expect(loadConfig({ EZC_BACKEND_URL: "https://api.example.com/" }).backendUrl).toBe("https://api.example.com");
		expect(loadConfig({ EZC_BACKEND_URL: "http://127.0.0.1:8000///" }).backendUrl).toBe("http://127.0.0.1:8000");

		for (const bad of ["not-a-url", "ftp://example.com", "ws://127.0.0.1:8000", "javascript:alert(1)", "   ", " http://127.0.0.1:8000"]) {
			expect(() => loadConfig({ EZC_BACKEND_URL: bad })).toThrow(/EZC_BACKEND_URL/);
		}
	});

	it("rejects empty or whitespace-padded segments in parseModelRef and EZC_MODEL", () => {
		expect(parseModelRef("anthropic/claude-sonnet-4-5")).toEqual({
			provider: "anthropic",
			modelId: "claude-sonnet-4-5",
		});
		expect(parseModelRef("openrouter/anthropic/claude-3.5")).toEqual({
			provider: "openrouter",
			modelId: "anthropic/claude-3.5",
		});

		for (const bad of ["", "noslash", "/model", "provider/", " /model", "provider/ ", " anthropic/claude", "anthropic/claude ", "anthropic / claude"]) {
			expect(() => parseModelRef(bad)).toThrow(/EZC_MODEL/);
			expect(() => loadConfig({ EZC_MODEL: bad })).toThrow(/EZC_MODEL/);
		}
	});
});

describe("UserSession fan-out isolation & duplicate asker guard", () => {
	async function makeUserSession() {
		const dir = tempDir();
		const plan = SessionHub.planSession(dir, "u-unit", true);
		const listeners: Array<(ev: AgentSessionEvent) => void> = [];
		const session = await AgentSession.create({
			model: TEST_MODEL,
			streamFn: scriptedStream([{ text: "ok" }]),
			tools: [],
			extensions: [],
			sessionFile: plan.sessionFile,
			sessionId: plan.sessionId,
		});
		const origSubscribe = session.subscribe.bind(session);
		session.subscribe = fn => {
			listeners.push(fn);
			return origSubscribe(fn);
		};
		const userSession = new UserSession(
			{ userId: "u-unit", email: "u@test.local", token: "tok" },
			session,
			async () => session,
		);
		const emit = (ev: AgentSessionEvent) => {
			for (const l of listeners) l(ev);
		};
		return { userSession, emit };
	}

	it("isolates throwing sockets in broadcast so healthy tabs still receive frames", async () => {
		const { userSession } = await makeUserSession();
		const received: HostFrame[] = [];

		userSession.attach({
			id: "broken-tab",
			send: () => {
				throw new Error("socket closed abruptly");
			},
		});
		userSession.attach({
			id: "healthy-tab",
			send: data => {
				received.push(JSON.parse(data) as HostFrame);
			},
		});

		expect(() => userSession.broadcast({ t: "bye", reason: "test" })).not.toThrow();
		expect(received).toEqual([{ t: "bye", reason: "test" }]);
		userSession.dispose();
	});

	it("isolates throwing socket sends during replay", async () => {
		const { userSession, emit } = await makeUserSession();
		let calls = 0;
		emit({
			type: "tool_approval_requested",
			sessionId: userSession.session.sessionId,
			toolCallId: "tc-1",
			toolName: "risky_write",
			input: { value: "x" },
			level: "simulate",
		});

		userSession.attach({
			id: "flaky-tab",
			send: () => {
				calls += 1;
				throw new Error("write EPIPE");
			},
		});

		expect(() => userSession.replay("flaky-tab")).not.toThrow();
		expect(calls).toBe(2); // snapshot + pending approval both attempted without aborting
		userSession.dispose();
	});

	it("fails closed on duplicate asker toolCallId without clobbering the first pending question", async () => {
		const { userSession, emit } = await makeUserSession();
		const req = {
			toolCallId: "ask-dup",
			question: "Pick one?",
			options: [{ label: "A" }, { label: "B" }],
		};

		emit({
			type: "question_requested",
			sessionId: userSession.session.sessionId,
			toolCallId: req.toolCallId,
			question: req.question,
			options: req.options,
		});

		const first = userSession.asker(req);
		const duplicate = await userSession.asker(req);
		expect(duplicate).toEqual({ cancelled: true });

		// First question is still intact and answerable.
		userSession.attach({ id: "tab-1", send: () => {} });
		userSession.dispatch("tab-1", { t: "answer", id: "ask-dup", selected: "A" });
		const firstAnswer = await first;
		expect(firstAnswer).toEqual({ selected: "A", answeredBy: "u@test.local" });
		userSession.dispose();
	});
});
