/**
 * Stand-in for `omp acp`: speaks the same protocol and does what the prompt says, so tests need no model.
 * Every argv and prompt it gets is appended to $FAKE_OMP_LOG.
 */
import { appendFileSync } from "node:fs";

const log = (entry: unknown) => appendFileSync(process.env.FAKE_OMP_LOG!, `${JSON.stringify(entry)}\n`);
log({ argv: process.argv.slice(2), pid: process.pid, secret: process.env.EZC_SERVER_SECRET ?? null });

type Json = Record<string, any>;
let mcp: Json;
let lastId = 100;
let calls = 0;
const permissions = new Map<number, (result: Json) => void>();
const send = (message: Json) => process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
const update = (body: Json) => send({ method: "session/update", params: { sessionId: "s1", update: body } });
const say = (text: string) => update({ sessionUpdate: "agent_message_chunk", content: { type: "text", text } });

async function rpc(method: string, params: Json): Promise<Json> {
	const headers = { "content-type": "application/json", ...Object.fromEntries(mcp.headers.map((h: Json) => [h.name, h.value])) };
	const response = await fetch(mcp.url, { method: "POST", headers, body: JSON.stringify({ jsonrpc: "2.0", id: ++lastId, method, params }) });
	return (await response.json()) as Json;
}

async function callTool(name: string, args: Json, announceLate = false): Promise<string> {
	const toolCallId = `t${++calls}`;
	const announce = () => update({ sessionUpdate: "tool_call", toolCallId, name: `mcp__ems_${name}`, status: "pending" });
	if (announceLate) {
		const pending = rpc("tools/call", { name, arguments: args });
		await Bun.sleep(50);
		say("before the call. ");
		announce();
		return JSON.stringify((await pending).result);
	}
	announce();
	const id = ++lastId;
	const { promise, resolve } = Promise.withResolvers<Json>();
	permissions.set(id, resolve);
	send({
		id,
		method: "session/request_permission",
		params: { toolCall: { toolCallId }, options: [{ optionId: "yes", kind: "allow_once" }, { optionId: "no", kind: "reject_once" }] },
	});
	if ((await promise).outcome.optionId !== "yes") return "permission denied";
	return JSON.stringify((await rpc("tools/call", { name, arguments: args })).result);
}

async function onPrompt(id: number, text: string): Promise<void> {
	const end = () => send({ id, result: { stopReason: "end_turn", usage: { inputTokens: 10, outputTokens: 5, cachedReadTokens: 2 } } });
	if (text.includes("FAIL")) {
		say("404 not found");
		send({ id, error: { code: -32603, message: "Internal error: Provider request failed: 404 not found" } });
	} else if (text.includes("OWN-TOOL")) {
		update({ sessionUpdate: "tool_call", toolCallId: "bash1", name: "bash", status: "pending" });
	} else if (text.includes("HANG")) {
		say("thinking about it");
	} else if (text.includes("CRASH")) {
		process.stderr.write("boom\n");
		process.exit(3);
	} else if (text.includes("LATE")) {
		say(`after: ${await callTool("lookup", { word: "a" }, true)}`);
		end();
	} else if (text.includes("TWO-TOOLS")) {
		const results = await Promise.all([callTool("lookup", { word: "a" }), callTool("lookup", { word: "b" })]);
		say(`got ${results.join(" and ")}`);
		end();
	} else if (text.includes("TOOL") && !text.includes("[result of")) {
		say("Let me look. ");
		say(`got ${await callTool("lookup", { word: "hello" })}`);
		end();
	} else {
		say("Hello ");
		say("there");
		end();
	}
}

let buffer = "";
for await (const chunk of process.stdin) {
	buffer += chunk.toString();
	const lines = buffer.split("\n");
	buffer = lines.pop() ?? "";
	for (const line of lines) {
		const message = JSON.parse(line) as Json;
		if (message.method === "initialize") send({ id: message.id, result: { protocolVersion: 1 } });
		else if (message.method === "session/new") {
			mcp = message.params.mcpServers[0];
			await rpc("initialize", { protocolVersion: "2025-11-25" });
			log({ tools: (await rpc("tools/list", {})).result.tools, unauthorized: (await fetch(mcp.url, { method: "POST" })).status });
			send({ id: message.id, result: { sessionId: "s1" } });
		} else if (message.method === "session/prompt") {
			const text = message.params.prompt[0].text as string;
			log({ prompt: text });
			void onPrompt(message.id, text);
		} else permissions.get(message.id)?.(message.result);
	}
}
