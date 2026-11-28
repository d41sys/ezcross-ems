import { afterEach, describe, expect, it } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { Type } from "@sinclair/typebox";
import { acknowledgementsExtension, defineTool, type EzcTool } from "@ezcross/ezc-harness";
import type { HostFrame, WireMessage } from "@ezcross/ezc-wire";
import { bootTestServer, TestClient, type TestServerHandle } from "./helpers.ts";

const servers: TestServerHandle[] = [];
const clients: TestClient[] = [];

afterEach(() => {
	while (clients.length) clients.pop()?.close();
	while (servers.length) servers.pop()?.stop();
});

async function boot(...args: Parameters<typeof bootTestServer>) {
	const server = await bootTestServer(...args);
	servers.push(server);
	return server;
}

async function connect(server: TestServerHandle) {
	const client = await TestClient.connect(server.url);
	clients.push(client);
	return client;
}

const deferred = () => {
	const { promise, resolve } = Promise.withResolvers<void>();
	return { promise, resolve };
};

const isOutcome = (f: HostFrame) => f.t === "outcome";
const isApproval = (f: HostFrame) => f.t === "approval-request";
const isToolStart = (f: HostFrame) => f.t === "event" && f.event.type === "tool_execution_start";

/**
 * Round-trips a junk frame: frames reach a socket in send order, so once the host's error for it
 * arrives, everything sent to this client before it has arrived too. Returns the frames seen.
 */
async function settled(client: TestClient): Promise<HostFrame[]> {
	client.sendRaw(JSON.stringify({ t: "barrier" }));
	const barrier = await client.expect("error");
	return client.all.filter(f => f !== barrier);
}

/** A read-level tool that returns once the test lets it. */
function gatedTool(gate: Promise<void>): EzcTool {
	return defineTool({
		name: "wait",
		label: "Wait",
		description: "blocks until released",
		level: "read",
		replay: "safe",
		parameters: Type.Object({}),
		async run() {
			await gate;
			return { outcome: "ok", data: { waited: true } };
		},
	});
}

const risky = defineTool({
	name: "risky_write",
	label: "Risky",
	description: "needs approval",
	level: "simulate",
	replay: "never",
	parameters: Type.Object({ value: Type.String() }),
	async run({ value }) {
		return { outcome: "ok", data: { wrote: value } };
	},
});

/** Messages the host settled live (`message_end`), keyed in arrival order. */
function settledMessages(...clientsSeen: TestClient[]): WireMessage[] {
	const byId = new Map<string, WireMessage>();
	for (const client of clientsSeen) {
		for (const frame of client.all) {
			if (frame.t === "event" && frame.event.type === "message_end" && frame.event.message.id) {
				byId.set(frame.event.message.id, frame.event.message);
			}
		}
	}
	return [...byId.values()];
}

const idsOf = (messages: WireMessage[]) => messages.map(m => m.id);
const logsOf = (server: TestServerHandle, userId: string) => {
	const dir = join(server.sessionDir, userId);
	return readdirSync(dir)
		.filter(name => name.endsWith(".jsonl"))
		.sort()
		.map(name => join(dir, name));
};

describe("reload replays the transcript", () => {
	it("idle: welcome, snapshot with stable ids, nothing else", async () => {
		const server = await boot({ steps: [{ text: "forecast ready" }] });
		const a = await connect(server);
		const first = await a.join("u:alice");
		expect(first.snapshot.messages).toEqual([]);
		a.send({ t: "prompt", text: "run M1" });
		await a.collectUntil(isOutcome);
		a.close();

		const b = await connect(server);
		const { welcome, snapshot } = await b.join("u:alice");
		expect(snapshot.sessionId).toBe(welcome.sessionId!);
		expect(snapshot.isStreaming).toBe(false);
		expect(snapshot.stream).toBeUndefined();
		expect(snapshot.activeTools).toEqual([]);
		expect(snapshot.messages.map(m => m.role)).toEqual(["user", "assistant"]);
		expect(idsOf(snapshot.messages)).toEqual([`${snapshot.sessionId}:0`, `${snapshot.sessionId}:1`]);
		expect((await settled(b)).map(f => f.t)).toEqual(["welcome", "snapshot"]);
	});

	it("mid-tool: running call listed, live ids continue, a third tab sees the same transcript", async () => {
		const gate = deferred();
		const server = await boot({
			tools: [gatedTool(gate.promise)],
			steps: [{ calls: [{ name: "wait", arguments: {} }] }, { text: "all done" }],
		});
		const a = await connect(server);
		await a.join("u:bob");
		a.send({ t: "prompt", text: "go" });
		await a.collectUntil(isToolStart);
		a.close();

		const b = await connect(server);
		const { snapshot } = await b.join("u:bob");
		const sid = snapshot.sessionId;
		expect(snapshot.isStreaming).toBe(true);
		expect(snapshot.activeTools).toEqual([{ toolCallId: "call-1", toolName: "wait", args: {} }]);
		expect(idsOf(snapshot.messages)).toEqual([`${sid}:0`, `${sid}:1`]);

		gate.resolve();
		await b.collectUntil(isOutcome);
		const live = settledMessages(a, b);
		expect(idsOf(live)).toEqual([0, 1, 2, 3].map(i => `${sid}:${i}`));

		const c = await connect(server);
		const final = await c.join("u:bob");
		expect(final.snapshot.isStreaming).toBe(false);
		expect(final.snapshot.activeTools).toEqual([]);
		expect(final.snapshot.messages).toEqual(live);
	});

	it("mid-stream: partial reply is the stream and the final message reuses its id", async () => {
		const hold = deferred();
		const server = await boot({ steps: [{ text: "partial then final", hold: hold.promise }] });
		const a = await connect(server);
		await a.join("u:carol");
		a.send({ t: "prompt", text: "talk" });
		await a.collectUntil(f => f.t === "event" && f.event.type === "message_update" && f.event.message.role === "assistant");
		a.close();

		const b = await connect(server);
		const { snapshot } = await b.join("u:carol");
		const sid = snapshot.sessionId;
		expect(snapshot.isStreaming).toBe(true);
		expect(snapshot.messages.map(m => m.role)).toEqual(["user"]);
		expect(snapshot.stream?.role).toBe("assistant");
		expect(snapshot.stream?.id).toBe(`${sid}:1`);

		hold.resolve();
		const rest = await b.collectUntil(isOutcome);
		const ended = rest.flatMap(f => (f.t === "event" && f.event.type === "message_end" ? [f.event.message] : []));
		expect(ended.map(m => m.id)).toEqual([`${sid}:1`]);
	});
});

describe("approvals survive reconnects", () => {
	it("re-sent once on attach with the same id, and not again after it is answered", async () => {
		const server = await boot({
			withApproval: true,
			tools: [risky],
			steps: [{ calls: [{ name: "risky_write", arguments: { value: "x" } }] }, { text: "written" }],
		});
		const a = await connect(server);
		await a.join("u:dave");
		a.send({ t: "prompt", text: "write" });
		const raised = (await a.collectUntil(isApproval)).find(isApproval);
		if (raised?.t !== "approval-request") throw new Error("approval not raised");
		a.close();

		const b = await connect(server);
		b.hello("u:dave");
		await b.expect("welcome");
		const frames = await settled(b);
		expect(frames.map(f => f.t)).toEqual(["welcome", "snapshot", "approval-request"]);
		expect(frames[2]).toEqual(raised);

		b.send({ t: "approve", id: raised.id });
		const rest = await b.collectUntil(isOutcome);
		expect(rest.some(f => f.t === "event" && f.event.type === "tool_execution_end")).toBe(true);
		expect(b.all.filter(isApproval)).toHaveLength(1);

		const c = await connect(server);
		c.hello("u:dave");
		await c.expect("welcome");
		expect((await settled(c)).map(f => f.t)).toEqual(["welcome", "snapshot"]);
	});

	it("raised while no socket is attached: delivered exactly once at the next attach", async () => {
		const gate = deferred();
		const server = await boot({
			withApproval: true,
			tools: [gatedTool(gate.promise), risky],
			steps: [
				{ calls: [{ name: "wait", arguments: {} }] },
				{ calls: [{ name: "risky_write", arguments: { value: "y" } }] },
				{ text: "written" },
			],
		});
		const a = await connect(server);
		await a.join("u:erin");
		a.send({ t: "prompt", text: "write later" });
		await a.collectUntil(isToolStart);
		a.close();
		// No client-side signal for "server saw the close" or "run reached the gate"; if the approval
		// were raised late the tab would get it live instead, still exactly once.
		while (server.connectionCount("erin") > 0) await Bun.sleep(5);
		gate.resolve();
		await Bun.sleep(100);

		const b = await connect(server);
		b.hello("u:erin");
		await b.expect("welcome");
		const frames = await settled(b);
		expect(frames.map(f => f.t)).toEqual(["welcome", "snapshot", "approval-request"]);
		const request = frames[2];
		if (request?.t !== "approval-request") throw new Error("missing approval");
		expect(request.toolName).toBe("risky_write");
		expect(frames[1]?.t === "snapshot" && frames[1].isStreaming).toBe(true);

		b.send({ t: "approve", id: request.id });
		const rest = await b.collectUntil(isOutcome);
		expect(rest.some(f => f.t === "outcome" && f.outcome === "completed")).toBe(true);
	});

	it("two tabs: both see the request, the answer settles both, a late answer only errors for its sender", async () => {
		const server = await boot({
			withApproval: true,
			tools: [risky],
			steps: [{ calls: [{ name: "risky_write", arguments: { value: "z" } }] }, { text: "written" }],
		});
		const a = await connect(server);
		const b = await connect(server);
		await a.join("u:frank");
		await b.join("u:frank");
		a.send({ t: "prompt", text: "write" });
		const raised = (await a.collectUntil(isApproval)).find(isApproval);
		await b.collectUntil(isApproval);
		if (raised?.t !== "approval-request") throw new Error("approval not raised");

		b.send({ t: "approve", id: raised.id });
		await a.collectUntil(f => f.t === "approval-end");
		await b.collectUntil(isOutcome);
		const ends = (client: TestClient) => client.all.filter(f => f.t === "approval-end");
		expect(ends(a)).toEqual([{ t: "approval-end", id: raised.id, approved: true }]);
		expect(ends(b)).toEqual(ends(a));

		a.send({ t: "deny", id: raised.id });
		const late = await a.expect("error");
		expect(late.t === "error" && late.code).toBe("approval_unknown");
		expect((await settled(b)).some(f => f.t === "error")).toBe(false);
	});
});

describe("questions survive reconnects", () => {
	const ask = {
		calls: [
			{
				name: "ask_user",
				arguments: { question: "Which model?", options: [{ label: "TiDE", description: "native 96 h" }, { label: "auto" }], recommended: 0 },
			},
		],
	};
	const isQuestion = (f: HostFrame) => f.t === "question-request";
	const isQuestionEnd = (f: HostFrame) => f.t === "question-end";

	it("raised while no socket is attached: delivered exactly once at the next attach, then answered", async () => {
		const gate = deferred();
		const server = await boot({
			extensions: [acknowledgementsExtension()],
			tools: [gatedTool(gate.promise)],
			steps: [{ calls: [{ name: "wait", arguments: {} }] }, ask, { text: "chose" }],
		});
		const a = await connect(server);
		await a.join("u:gina");
		a.send({ t: "prompt", text: "pick a model" });
		await a.collectUntil(isToolStart);
		a.close();
		while (server.connectionCount("gina") > 0) await Bun.sleep(5);
		gate.resolve();
		await Bun.sleep(100);

		const b = await connect(server);
		b.hello("u:gina");
		await b.expect("welcome");
		const frames = await settled(b);
		expect(frames.map(f => f.t)).toEqual(["welcome", "snapshot", "question-request"]);
		expect(frames[2]).toEqual({
			t: "question-request",
			id: "call-2",
			question: "Which model?",
			options: [{ label: "TiDE", description: "native 96 h" }, { label: "auto" }],
			recommended: 0,
		});

		b.send({ t: "answer", id: "call-2", selected: "TiDE" });
		const rest = await b.collectUntil(isOutcome);
		expect(rest.some(f => f.t === "outcome" && f.outcome === "completed")).toBe(true);
		expect(b.all.filter(isQuestion)).toHaveLength(1);
		const result = b.all.find(f => f.t === "event" && f.event.type === "tool_execution_end");
		expect(JSON.stringify(result)).toContain("TiDE");
		expect(JSON.stringify(result)).toContain("u:gina@test.local");

		const c = await connect(server);
		c.hello("u:gina");
		await c.expect("welcome");
		expect((await settled(c)).map(f => f.t)).toEqual(["welcome", "snapshot"]);
	});

	it("two tabs: the answer from one ends the question in both, a late answer only errors for its sender", async () => {
		const server = await boot({ extensions: [acknowledgementsExtension()], tools: [], steps: [ask, { text: "chose" }] });
		const a = await connect(server);
		const b = await connect(server);
		await a.join("u:hana");
		await b.join("u:hana");
		a.send({ t: "prompt", text: "pick a model" });
		await a.collectUntil(isQuestion);
		await b.collectUntil(isQuestion);

		b.send({ t: "answer", id: "call-1", custom: "the one from last week" });
		await a.collectUntil(isQuestionEnd);
		await b.collectUntil(isOutcome);
		const ends = (client: TestClient) => client.all.filter(isQuestionEnd);
		expect(ends(a)).toEqual([{ t: "question-end", id: "call-1" }]);
		expect(ends(b)).toEqual(ends(a));

		a.send({ t: "answer", id: "call-1", selected: "auto" });
		const late = await a.expect("error");
		expect(late.t === "error" && late.code).toBe("question_unknown");
		expect((await settled(b)).some(f => f.t === "error")).toBe(false);
	});

	it("an answer that fits no option errors for its sender and leaves the question open", async () => {
		const server = await boot({ extensions: [acknowledgementsExtension()], tools: [], steps: [ask, { text: "chose" }] });
		const a = await connect(server);
		await a.join("u:ivan");
		a.send({ t: "prompt", text: "pick a model" });
		await a.collectUntil(isQuestion);

		a.send({ t: "answer", id: "call-1", selected: "TFT" });
		const bad = await a.expect("error");
		expect(bad.t === "error" && bad.code).toBe("answer_invalid");
		a.send({ t: "answer", id: "call-1", custom: "   " });
		expect((await a.expect("error")).t === "error").toBe(true);

		a.send({ t: "answer", id: "call-1", selected: "auto" });
		const rest = await a.collectUntil(isOutcome);
		expect(rest.some(f => f.t === "outcome" && f.outcome === "completed")).toBe(true);
	});

	it("Stop while a question is open ends it in every tab and the run finishes aborted", async () => {
		const server = await boot({ extensions: [acknowledgementsExtension()], tools: [], steps: [ask, { text: "never" }] });
		const a = await connect(server);
		const b = await connect(server);
		await a.join("u:jane");
		await b.join("u:jane");
		a.send({ t: "prompt", text: "pick a model" });
		await a.collectUntil(isQuestion);
		await b.collectUntil(isQuestion);

		a.send({ t: "abort" });
		await a.collectUntil(isQuestionEnd);
		await b.collectUntil(isQuestionEnd);
		const done = await a.collectUntil(isOutcome);
		expect(done.some(f => f.t === "outcome" && f.outcome === "aborted")).toBe(true);
		expect(b.all.filter(isQuestionEnd)).toHaveLength(1);
	});
});

describe("new_session", () => {
	it("idle: every attached tab gets an empty snapshot of a fresh file; the old log is untouched", async () => {
		const server = await boot({ steps: [{ text: "one" }, { text: "two" }] });
		const a = await connect(server);
		const b = await connect(server);
		const { snapshot: before } = await a.join("u:gina");
		await b.join("u:gina");
		a.send({ t: "prompt", text: "first" });
		await a.collectUntil(isOutcome);
		const [oldLog] = logsOf(server, "gina");
		const oldBytes = readFileSync(oldLog!, "utf8");

		a.send({ t: "new_session" });
		const fresh = await a.expect("snapshot");
		const fresh2 = await b.expect("snapshot");
		if (fresh.t !== "snapshot" || fresh2.t !== "snapshot") throw new Error("expected snapshots");
		expect(fresh2).toEqual(fresh);
		expect(fresh.sessionId).not.toBe(before.sessionId);
		expect(fresh).toMatchObject({ messages: [], isStreaming: false, activeTools: [] });

		b.send({ t: "prompt", text: "second" });
		const rest = await b.collectUntil(isOutcome);
		const ids = rest.flatMap(f => (f.t === "event" && f.event.type === "message_end" ? [f.event.message.id] : []));
		expect(ids).toEqual([`${fresh.sessionId}:0`, `${fresh.sessionId}:1`]);
		expect(logsOf(server, "gina")).toHaveLength(2);
		expect(readFileSync(oldLog!, "utf8")).toBe(oldBytes);

		const c = await connect(server);
		const { snapshot } = await c.join("u:gina");
		expect(snapshot.sessionId).toBe(fresh.sessionId);
		expect(snapshot.messages.map(m => m.role)).toEqual(["user", "assistant"]);
	});

	it("busy: rejected with session_busy, the run finishes in the same session", async () => {
		const hold = deferred();
		const server = await boot({ steps: [{ text: "slow reply", hold: hold.promise }] });
		const a = await connect(server);
		const { snapshot: before } = await a.join("u:hank");
		a.send({ t: "prompt", text: "talk" });
		await a.collectUntil(f => f.t === "event" && f.event.type === "message_update" && f.event.message.role === "assistant");

		a.send({ t: "new_session" });
		const rejected = await a.expect("error");
		expect(rejected.t === "error" && rejected.code).toBe("session_busy");

		hold.resolve();
		const rest = await a.collectUntil(isOutcome);
		expect(rest.some(f => f.t === "outcome" && f.outcome === "completed")).toBe(true);
		expect(a.all.some(f => f.t === "snapshot" && f !== a.all[1])).toBe(false);
		expect(logsOf(server, "hank")).toHaveLength(1);

		const b = await connect(server);
		const { snapshot } = await b.join("u:hank");
		expect(snapshot.sessionId).toBe(before.sessionId);
		expect(snapshot.messages.map(m => m.role)).toEqual(["user", "assistant"]);
	});
});

describe("server restart", () => {
	it("resumes the newest session file and keeps numbering ids", async () => {
		const first = await boot({ steps: [{ text: "old one" }, { text: "new one" }] });
		const sessionDir = first.sessionDir;
		const a = await connect(first);
		await a.join("u:ivy");
		a.send({ t: "prompt", text: "old question" });
		await a.collectUntil(isOutcome);
		a.send({ t: "new_session" });
		await a.expect("snapshot");
		a.send({ t: "prompt", text: "new question" });
		await a.collectUntil(isOutcome);
		a.close();
		servers.pop()?.stop();

		const second = await boot({ sessionDir, steps: [{ text: "after restart" }] });
		const b = await connect(second);
		const { snapshot } = await b.join("u:ivy");
		const sid = snapshot.sessionId;
		expect(snapshot.messages.map(m => m.role)).toEqual(["user", "assistant"]);
		expect(JSON.stringify(snapshot.messages[0]?.role === "user" && snapshot.messages[0].content)).toContain("new question");

		b.send({ t: "prompt", text: "still here?" });
		const rest = await b.collectUntil(isOutcome);
		const ids = rest.flatMap(f => (f.t === "event" && f.event.type === "message_end" ? [f.event.message.id] : []));
		expect(ids).toEqual([`${sid}:2`, `${sid}:3`]);
		expect(logsOf(second, "ivy")).toHaveLength(2);
	});
});
