/**
 * Stand-in for an ACP agent: speaks the protocol and does what the prompt says, so tests need no model.
 * $FAKE_ACP_KIND picks how it announces tool calls. Every start, session and prompt is appended to $FAKE_ACP_LOG.
 */
import { appendFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";

const log = (entry: unknown) => appendFileSync(process.env.FAKE_ACP_LOG!, `${JSON.stringify(entry)}\n`);
log({ argv: process.argv.slice(2), pid: process.pid, env: process.env });

type Json = Record<string, any>;
const kind = process.env.FAKE_ACP_KIND ?? "omp";
const loginFile = process.env.CODEX_HOME && `${process.env.CODEX_HOME}/auth.json`;
let mcp: Json;
let lastId = 100;
let calls = 0;
const permissions = new Map<number, (result: Json) => void>();
const send = (message: Json) => process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
const update = (body: Json) => send({ method: "session/update", params: { sessionId: "s1", update: body } });
const say = (text: string, messageId = "m1") => update({ sessionUpdate: "agent_message_chunk", messageId, content: { type: "text", text } });

/** Model `big` has reasoning levels, `small` has none; Claude Code lists its models in a group. */
const settings: Json = { mode: "auto", model: "big", effort: "low" };
const configOptions = (): Json[] => {
	const models = [{ value: "big", name: "Big", description: "Thinks" }, { value: "small", name: "Small" }];
	const levels = ["low", "xhigh", "ultra"].map(value => ({ value, name: value }));
	return [
		{ type: "select", id: "mode", category: "mode", currentValue: settings.mode, options: [{ value: "auto", name: "Auto" }] },
		{
			type: "select",
			id: "model",
			category: "model",
			currentValue: settings.model,
			options: kind === "claude-code" ? [{ group: "all", name: "All", options: models }] : models,
		},
		...(settings.model === "big"
			? [{ type: "select", id: "effort", category: "thought_level", currentValue: settings.effort, options: levels }]
			: []),
	];
};

/** The `tool_call` fields each real agent sends for a tool of our server. */
const announcement = (name: string, args: Json): Json => {
	if (kind === "codex") return { title: `ems: ${name}`, rawInput: { server: "ems", tool: name, arguments: args }, _meta: { is_mcp_tool_call: true } };
	if (kind === "claude-code") return { title: `ems: ${name}`, _meta: { claudeCode: { toolName: `mcp__ems__${name}` } } };
	return { name: `mcp__ems_${name}` };
};

async function rpc(method: string, params: Json): Promise<Json> {
	const headers = { "content-type": "application/json", ...Object.fromEntries(mcp.headers.map((h: Json) => [h.name, h.value])) };
	const response = await fetch(mcp.url, { method: "POST", headers, body: JSON.stringify({ jsonrpc: "2.0", id: ++lastId, method, params }) });
	return (await response.json()) as Json;
}

async function callTool(name: string, args: Json, announceLate = false): Promise<string> {
	const toolCallId = `t${++calls}`;
	const announce = () => update({ sessionUpdate: "tool_call", toolCallId, ...announcement(name, args), status: "pending" });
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
	const end = () => {
		if (text.includes("CONTEXT")) update({ sessionUpdate: "usage_update", used: 48_200, size: 272_000 });
		send({ id, result: { stopReason: "end_turn", usage: { inputTokens: 10, outputTokens: 5, cachedReadTokens: 2 } } });
	};
	if (text.includes("FAIL")) {
		say("404 not found");
		send({ id, error: { code: -32603, message: "Internal error: Provider request failed: 404 not found" } });
	} else if (text.includes("TWO-MESSAGES")) {
		say("Checking");
		say(" first.");
		say("Done.", "m2");
		end();
	} else if (text.includes("OWN-TOOL")) {
		const own = kind === "codex" ? { title: "Editing files", kind: "edit" } : { name: "bash" };
		update({ sessionUpdate: "tool_call", toolCallId: "own1", ...own, status: "pending" });
	} else if (text.includes("LOOKUP-ON")) {
		// "LOOKUP-ON <server>": Codex reads what an MCP server offers, then calls a tool whose announcement comes late.
		const server = text.split("LOOKUP-ON ")[1];
		const rawInput = { server, tool: "list_mcp_resources", arguments: {} };
		update({ sessionUpdate: "tool_call", toolCallId: "own1", title: `${server}: list_mcp_resources`, rawInput, _meta: { is_mcp_tool_call: true } });
		say(`after: ${await callTool("lookup", { word: "a" }, true)}`);
		end();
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
		else if (message.method === "authenticate") {
			log({ authenticate: message.params });
			if (process.env.FAKE_ACP_LOGIN === "hang") continue;
			if (process.env.FAKE_ACP_LOGIN === "fail") send({ id: message.id, error: { code: -32000, message: "Sign-in did not complete" } });
			else {
				writeFileSync(loginFile!, "{}");
				send({ id: message.id, result: {} });
			}
		} else if (message.method === "session/set_config_option") {
			log({ option: message.params });
			settings[message.params.configId] = message.params.value;
			send({ id: message.id, result: { configOptions: configOptions() } });
		} else if (message.method === "session/new" && kind === "codex" && !existsSync(loginFile!)) {
			send({ id: message.id, error: { code: -32000, message: "Authentication required" } });
		} else if (message.method === "session/new" && kind === "codex" && !readFileSync(JSON.parse(process.env.CODEX_CONFIG!).model_instructions_file, "utf8")) {
			send({ id: message.id, error: { code: -32603, message: "model instructions file is empty" } });
		} else if (message.method === "session/new") {
			mcp = message.params.mcpServers[0];
			await rpc("initialize", { protocolVersion: "2025-11-25" });
			log({ meta: message.params._meta, tools: (await rpc("tools/list", {})).result.tools, unauthorized: (await fetch(mcp.url, { method: "POST" })).status });
			send({ id: message.id, result: { sessionId: "s1", configOptions: configOptions() } });
		} else if (message.method === "session/prompt") {
			const text = message.params.prompt[0].text as string;
			log({ prompt: text });
			void onPrompt(message.id, text);
		} else permissions.get(message.id)?.(message.result);
	}
}
