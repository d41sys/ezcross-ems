/**
 * Test helpers: free port, WS client, scripted session surface.
 */

import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Type } from "@sinclair/typebox";
import {
	type AssistantMessage,
	AssistantMessageEventStreamImpl,
	emptyUsage,
	type Model,
	type StreamFn,
	type ToolCall,
} from "@ezcross/ezc-ai";
import { approvalExtension, defineTool, type EzcTool } from "@ezcross/ezc-harness";
import {
	WIRE_PROTO,
	decodeHostFrame,
	encodeFrame,
	type ClientFrame,
	type HostFrame,
} from "@ezcross/ezc-wire";
import { startServer, type RunningServer, type ServerConfig } from "../src/index.ts";

export type ScriptStep =
	| { text: string; /** Stream a few characters, then wait for this promise before finishing. */ hold?: Promise<void> }
	| { calls: Array<{ name: string; arguments: Record<string, unknown> }> };

export const TEST_MODEL: Model = {
	id: "scripted-1",
	name: "scripted",
	api: "scripted",
	provider: "test",
	baseUrl: "test://",
	reasoning: false,
	input: ["text"],
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
	contextWindow: 100_000,
	maxTokens: 4096,
};

export function scriptedStream(steps: ScriptStep[]): StreamFn {
	const queue = [...steps];
	let callNo = 0;
	return () => {
		const step: ScriptStep = queue.shift() ?? { text: "done" };
		const content: AssistantMessage["content"] =
			"text" in step
				? [{ type: "text", text: step.text }]
				: step.calls.map(
						(call): ToolCall => ({
							type: "toolCall",
							id: `call-${++callNo}`,
							name: call.name,
							arguments: call.arguments,
						}),
					);
		const message: AssistantMessage = {
			role: "assistant",
			content,
			api: TEST_MODEL.api,
			provider: TEST_MODEL.provider,
			model: TEST_MODEL.id,
			usage: emptyUsage(),
			stopReason: "text" in step ? "stop" : "toolUse",
			timestamp: Date.now(),
		};
		const stream = new AssistantMessageEventStreamImpl();
		const text = "text" in step ? step.text : "";
		const hold = "text" in step ? step.hold : undefined;
		const finish = () => stream.push({ type: "done", reason: message.stopReason as "stop" | "toolUse", message });
		queueMicrotask(() => {
			stream.push({ type: "start", partial: { ...message, content: [] } });
			if (!hold) {
				finish();
				return;
			}
			// Half-written reply until the test releases it.
			const partial: AssistantMessage = { ...message, content: [{ type: "text", text: text.slice(0, 4) }] };
			stream.push({ type: "text_start", contentIndex: 0, partial });
			stream.push({ type: "text_delta", contentIndex: 0, delta: text.slice(0, 4), partial });
			void hold.then(finish);
		});
		return stream;
	};
}

export function tempDir(): string {
	return mkdtempSync(join(tmpdir(), "ezc-server-"));
}

export function pingTool(): EzcTool {
	return defineTool({
		name: "ping",
		label: "Ping",
		description: "Return pong",
		level: "read",
		replay: "safe",
		parameters: Type.Object({ i: Type.Optional(Type.String()) }),
		async run() {
			return { outcome: "ok", data: { pong: true } };
		},
	});
}

export function riskyTool(): EzcTool {
	return defineTool({
		name: "risky_write",
		label: "Risky write",
		description: "Needs approval",
		level: "simulate",
		replay: "never",
		parameters: Type.Object({ value: Type.String() }),
		async run({ value }) {
			return { outcome: "ok", data: { wrote: value } };
		},
	});
}

// Probe on loopback, the address bootTestServer binds: a wildcard probe can return a port that another
// app holds on 127.0.0.1 only (see the note in ezc-ai/test/openai-server.ts).
export async function freePort(): Promise<number> {
	const probe = Bun.serve({
		hostname: "127.0.0.1",
		port: 0,
		fetch: () => new Response("ok"),
	});
	const port = probe.port;
	probe.stop(true);
	if (port === undefined) throw new Error("Bun.serve did not bind a port");
	return port;
}

export interface TestServerHandle extends RunningServer {
	sessionDir: string;
}

export async function bootTestServer(
	overrides: Partial<ServerConfig> & {
		steps?: ScriptStep[];
		withApproval?: boolean;
	} = {},
): Promise<TestServerHandle> {
	const port = overrides.port ?? (await freePort());
	const sessionDir = overrides.sessionDir ?? tempDir();
	const steps = overrides.steps ?? [{ text: "hello from script" }];
	const tools = overrides.tools ?? [pingTool()];
	const extensions = overrides.withApproval
		? [approvalExtension()]
		: (overrides.extensions ?? []);

	const server = startServer({
		hostname: "127.0.0.1",
		backendUrl: "http://127.0.0.1:9",
		serverSecret: "test-secret",
		modelRef: "test/scripted-1",
		devRedeem: false,
		nodeEnv: "test",
		redeemTicket: async ticket => {
			if (ticket === "bad") throw new Error("bad ticket");
			return {
				userId: ticket.startsWith("u:") ? ticket.slice(2) : "user-1",
				email: `${ticket}@test.local`,
				token: `tok-${ticket}`,
			};
		},
		...overrides,
		port,
		sessionDir,
		model: overrides.model ?? TEST_MODEL,
		streamFn: overrides.streamFn ?? scriptedStream(steps),
		tools: overrides.tools ?? tools,
		extensions: overrides.extensions ?? extensions,
	});

	return { ...server, sessionDir };
}

export class TestClient {
	readonly all: HostFrame[] = [];
	#queue: HostFrame[] = [];
	#waiters: Array<(frame: HostFrame) => void> = [];
	readonly ws: WebSocket;

	private constructor(ws: WebSocket) {
		this.ws = ws;
		ws.addEventListener("message", ev => {
			const frame = decodeHostFrame(String(ev.data));
			this.all.push(frame);
			const waiter = this.#waiters.shift();
			if (waiter) waiter(frame);
			else this.#queue.push(frame);
		});
	}

	static async connect(url: string): Promise<TestClient> {
		const ws = new WebSocket(url);
		await new Promise<void>((resolve, reject) => {
			ws.addEventListener("open", () => resolve(), { once: true });
			ws.addEventListener("error", () => reject(new Error("ws open failed")), { once: true });
		});
		return new TestClient(ws);
	}

	send(frame: ClientFrame): void {
		this.ws.send(encodeFrame(frame));
	}

	sendRaw(text: string): void {
		this.ws.send(text);
	}

	hello(ticket: string, proto = WIRE_PROTO, name?: string): void {
		const frame: ClientFrame = { t: "hello", proto, ticket };
		if (name !== undefined) frame.name = name;
		this.send(frame);
	}

	/** `hello`, then the two frames the host sends in the same tick: `welcome`, `snapshot`. */
	async join(ticket: string): Promise<{
		welcome: Extract<HostFrame, { t: "welcome" }>;
		snapshot: Extract<HostFrame, { t: "snapshot" }>;
	}> {
		this.hello(ticket);
		const welcome = await this.next();
		const snapshot = await this.next();
		if (welcome.t !== "welcome" || snapshot.t !== "snapshot") {
			throw new Error(`expected welcome, snapshot; got ${welcome.t}, ${snapshot.t}`);
		}
		return { welcome, snapshot };
	}

	async next(timeoutMs = 4000): Promise<HostFrame> {
		if (this.#queue.length > 0) return this.#queue.shift()!;
		return new Promise<HostFrame>((resolve, reject) => {
			const timer = setTimeout(() => {
				reject(new Error(`timeout waiting for frame; saw=${this.all.map(f => f.t).join(",")}`));
			}, timeoutMs);
			this.#waiters.push(frame => {
				clearTimeout(timer);
				resolve(frame);
			});
		});
	}

	async expect(t: HostFrame["t"], timeoutMs = 4000): Promise<HostFrame> {
		const deadline = Date.now() + timeoutMs;
		while (Date.now() < deadline) {
			const frame = await this.next(Math.max(50, deadline - Date.now()));
			if (frame.t === t) return frame;
		}
		throw new Error(`timeout expecting t=${t}; saw=${this.all.map(f => f.t).join(",")}`);
	}

	async collectUntil(pred: (f: HostFrame) => boolean, timeoutMs = 6000): Promise<HostFrame[]> {
		const got: HostFrame[] = [];
		const deadline = Date.now() + timeoutMs;
		while (Date.now() < deadline) {
			const f = await this.next(Math.max(50, deadline - Date.now()));
			got.push(f);
			if (pred(f)) return got;
		}
		throw new Error(`collectUntil timeout; frames=${got.map(f => f.t).join(",")}`);
	}

	close(): void {
		this.ws.close();
	}
}

export { WIRE_PROTO };
