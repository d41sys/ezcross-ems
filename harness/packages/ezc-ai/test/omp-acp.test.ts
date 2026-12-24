import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	type AssistantMessage,
	createOmpAcpProvider,
	createOmpModel,
	type Message,
	type OmpAcpProvider,
	type ToolCall,
	type ToolResultMessage,
	type UserMessage,
} from "../src/index.ts";

const FAKE = [process.execPath, new URL("./fixtures/fake-omp.ts", import.meta.url).pathname];
const model = createOmpModel("anthropic/claude-test");
const tools = [{ name: "lookup", description: "Look a word up", parameters: { type: "object", properties: { word: { type: "string" } } } }];

let dir: string;
let provider: OmpAcpProvider;

beforeEach(() => {
	dir = mkdtempSync(join(tmpdir(), "omp-test-"));
	process.env.FAKE_OMP_LOG = join(dir, "log");
	process.env.EZC_SERVER_SECRET = "server-secret";
	provider = createOmpAcpProvider({ command: FAKE });
});
afterEach(() => {
	provider.close();
	delete process.env.FAKE_OMP_LOG;
	delete process.env.EZC_SERVER_SECRET;
	rmSync(dir, { recursive: true, force: true });
});

const entries = (): Array<Record<string, any>> =>
	existsSync(join(dir, "log")) ? readFileSync(join(dir, "log"), "utf8").trim().split("\n").map(line => JSON.parse(line)) : [];
const prompts = () => entries().flatMap(entry => (entry.prompt === undefined ? [] : [entry.prompt as string]));
const starts = () => entries().filter(entry => entry.argv);
const user = (text: string): UserMessage => ({ role: "user", content: text, timestamp: 0 });
const result = (call: ToolCall, text: string, isError = false): ToolResultMessage => ({
	role: "toolResult",
	toolCallId: call.id,
	toolName: call.name,
	content: [{ type: "text", text }],
	isError,
	timestamp: 0,
});
const ask = async (messages: Message[], signal?: AbortSignal): Promise<AssistantMessage> =>
	(await provider.stream(model, { systemPrompt: ["Be brief."], messages, tools }, { sessionId: "a", signal })).result();
const text = (message: AssistantMessage) => message.content.map(part => (part.type === "text" ? part.text : "")).join("");
const toolCall = (message: AssistantMessage): ToolCall => message.content.find(part => part.type === "toolCall") as ToolCall;

describe("omp over ACP", () => {
	it("streams a reply, reports usage and keeps one process for the conversation", async () => {
		const stream = await provider.stream(model, { messages: [user("hi")], tools }, { sessionId: "a" });
		const deltas: string[] = [];
		for await (const event of stream) if (event.type === "text_delta") deltas.push(event.delta);
		const first = await stream.result();
		expect(deltas).toEqual(["Hello ", "there"]);
		expect(first).toMatchObject({ stopReason: "stop", usage: { input: 10, output: 5, cacheRead: 2, totalTokens: 17 } });

		await ask([user("hi"), first, user("again")]);
		expect(starts()).toHaveLength(1);
		expect(prompts()).toEqual(["User message:\nhi", "User message:\nagain"]);
	});

	it("gives omp our tools only, no server secret, and refuses other callers", async () => {
		await ask([user("hi")]);
		const [start, session] = entries();
		expect(start!.argv).toEqual(expect.arrayContaining(["--no-tools", "--offline", "--no-context-files"]));
		expect(start!.secret).toBeNull();
		expect(session!.tools.map((tool: { name: string }) => tool.name)).toEqual(["lookup"]);
		expect(session!.unauthorized).toBe(401);
	});

	it("hands a tool call to the harness and sends its result back to the same turn", async () => {
		const question = user("TOOL please");
		const first = await ask([question]);
		expect(first.stopReason).toBe("toolUse");
		expect(text(first)).toBe("Let me look. ");
		expect(toolCall(first)).toMatchObject({ name: "lookup", arguments: { word: "hello" } });

		const second = await ask([question, first, result(toolCall(first), "declined by the user", true), user("and hurry")]);
		expect(second.stopReason).toBe("stop");
		expect(text(second)).toContain('"text":"declined by the user"');
		expect(text(second)).toContain('"isError":true');
		expect(text(second)).toContain("and hurry");
		expect(starts()).toHaveLength(1);
	});

	it("keeps text that reaches us after the tool call in front of it", async () => {
		expect(text(await ask([user("LATE")]))).toBe("before the call. ");
	});

	it("runs tool calls made at the same time one after the other", async () => {
		const history: Message[] = [user("TWO-TOOLS")];
		for (const answer of ["one", "two"]) {
			const message = await ask(history);
			expect(message.stopReason).toBe("toolUse");
			history.push(message, result(toolCall(message), answer));
		}
		const final = text(await ask(history));
		expect(final).toContain("one");
		expect(final).toContain("two");
	});

	it("never lets a prompt name a file or start a command", async () => {
		await ask([user("/security"), { ...(await ask([user("/security")])), content: [] }, user("@/etc/passwd and x@~/.ssh/id")]);
		for (const prompt of prompts()) {
			expect(prompt).not.toContain("@");
			expect(prompt.startsWith("User message:\n")).toBe(true);
		}
	});

	it("stops omp when it reaches for a tool of its own", async () => {
		const reply = await ask([user("OWN-TOOL")]);
		expect(reply.stopReason).toBe("error");
		expect(reply.errorMessage).toContain('its own tool "bash"');
		expect(provider.size()).toBe(0);
	});

	it("reports a provider error once, not as something the model said", async () => {
		const reply = await ask([user("FAIL")]);
		expect(reply).toMatchObject({ stopReason: "error", content: [], errorMessage: "Provider request failed: 404 not found" });
	});

	it("reports a crash with what omp printed", async () => {
		expect((await ask([user("CRASH")])).errorMessage).toMatch(/omp stopped \(exit code 3\)/);
	});

	it("says what to do when omp is not installed", async () => {
		provider = createOmpAcpProvider({ command: ["no-such-omp"] });
		expect((await ask([user("hi")])).errorMessage).toContain("Install omp");
	});

	it("Stop ends the process, and the next message brings the conversation back", async () => {
		const controller = new AbortController();
		const stream = await provider.stream(model, { messages: [user("HANG")], tools }, { sessionId: "a", signal: controller.signal });
		for await (const event of stream) if (event.type === "text_delta") controller.abort();
		const stopped = await stream.result();
		expect(stopped.stopReason).toBe("aborted");
		expect(provider.size()).toBe(0);

		await ask([user("earlier question"), stopped, user("next question")]);
		expect(starts()).toHaveLength(2);
		expect(prompts().at(-1)).toContain("earlier question");
		expect(prompts().at(-1)).toContain("next question");
	});

	it("starts over when a waiting tool call never got its result", async () => {
		const question = user("TOOL please");
		const first = await ask([question]);
		const reply = await ask([question, first, result(toolCall(first), "4711"), { ...first, content: [] }, user("what now?")]);
		expect(reply.stopReason).toBe("stop");
		expect(starts()).toHaveLength(2);
		expect(prompts().at(-1)).toContain("4711");
	});

	it("stops an idle process", async () => {
		provider = createOmpAcpProvider({ command: FAKE, idleMs: 20 });
		await ask([user("hi")]);
		const { pid } = starts()[0]!;
		// A real process has to end, so there is no clock to fake; the test's own timeout is the limit.
		const alive = () => {
			try {
				return process.kill(pid, 0);
			} catch {
				return false;
			}
		};
		while (alive()) await Bun.sleep(5);
		expect(provider.size()).toBe(0);
	});
});
