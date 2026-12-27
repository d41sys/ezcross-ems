/**
 * ACP provider: a model through an agent on this machine (omp, Codex, Claude Code; see `acp-agents.ts`).
 *
 * ACP (Agent Client Protocol) talks to a whole agent, not to a model, so the agent runs its own loop. To keep
 * approval, Stop, claim check and audit in the harness, it gets no tools of its own, only ours over MCP:
 * when it calls one, the current assistant message ends with that tool call, the harness loop decides and
 * runs it, and the result answers the MCP request still waiting in the agent.
 *
 * The harness transcript is the source of truth. Whenever the agent process and the transcript no longer line
 * up (Stop, a gate that ended the run, a restart, an idle process), the process is dropped and a new one gets
 * the conversation as text.
 */

import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	type AssistantMessage,
	type AssistantMessageEventStream,
	type Context,
	emptyUsage,
	type Message,
	type Model,
	type SimpleStreamOptions,
	type StreamFn,
	type Tool,
	type ToolCall,
	type ToolResultMessage,
	type Usage,
} from "../types.ts";
import { AssistantMessageEventStreamImpl } from "../utils/event-stream.ts";
import { record } from "../utils/record.ts";
import { type AcpAgentProfile, type AcpLaunchContext, MCP_SERVER } from "./acp-agents.ts";

const ACP_API = "acp";
/** The first start may have to download the agent. */
const START_TIMEOUT_MS = 10 * 60_000;
const IDLE_MS = 10 * 60_000;
/** How long an MCP call waits for its `tool_call` update, which proves all text before it has arrived. */
const ORDER_WAIT_MS = 1_000;
/** JSON-RPC code ACP reserves for "sign in first". */
const AUTH_REQUIRED = -32000;

export interface AcpProviderOptions {
	/** Replaces the profile's command; tests pass a fake agent. */
	command?: readonly string[];
	/** Stop an unused agent process after this long. */
	idleMs?: number;
	/** The agent refused a request because it has no valid account. */
	onAuthRequired?: () => void;
}

export interface AcpProvider {
	stream: StreamFn;
	/**
	 * Runs the profile's sign-in (it opens the user's browser) and resolves once the account is stored.
	 * Aborting stops the agent, and with it the pending sign-in.
	 */
	signIn(signal: AbortSignal): Promise<void>;
	/** Asks the agent which models the account may use. Starts a process for it and sends no prompt. */
	listModels(model: Model): Promise<AcpModelList>;
	/** Live agent processes that hold a conversation. */
	size(): number;
	close(): void;
}

export interface AcpChoice {
	id: string;
	name: string;
	description?: string;
}

export interface AcpModelOption extends AcpChoice {
	/** Reasoning levels this model supports; empty when it has no such setting. */
	levels: AcpChoice[];
}

export interface AcpModelList {
	models: AcpModelOption[];
	/** What the agent uses unless told otherwise. */
	current: { id: string; level?: string };
}

/** Model entry for `<agent>/<id>`; limits are the agent's to enforce, and the window comes with each answer. */
export function createAcpModel(agent: AcpAgentProfile, id: string): Model {
	return {
		id,
		name: id === "default" ? agent.name : id,
		api: ACP_API,
		provider: agent.id,
		baseUrl: "",
		reasoning: false,
		input: ["text"],
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow: 0,
		maxTokens: 64_000,
	};
}

class AuthRequiredError extends Error {}

/** A setting the agent offers for its session; ACP calls the reasoning level `thought_level`. */
interface ConfigOption {
	id: string;
	category: string;
	currentValue: string;
	choices: AcpChoice[];
}

/** Reads `configOptions`, whose choices may come in named groups; entries it cannot use are skipped. */
function parseConfigOptions(raw: unknown): ConfigOption[] {
	if (!Array.isArray(raw)) return [];
	return raw.flatMap(option => {
		const { id, category, currentValue, options } = record(option);
		if (typeof id !== "string" || typeof category !== "string" || typeof currentValue !== "string" || !Array.isArray(options)) return [];
		const choices = options
			.flatMap(entry => record(entry).options ?? [entry])
			.flatMap((entry): AcpChoice[] => {
				const { value, name, description } = record(entry);
				if (typeof value !== "string" || typeof name !== "string") return [];
				return [{ id: value, name, ...(typeof description === "string" && description ? { description } : {}) }];
			});
		return [{ id, category, currentValue, choices }];
	});
}

type AgentItem =
	| { type: "text" | "thinking"; text: string }
	| { type: "tool"; call: ToolCall }
	| { type: "end"; stopReason: string; usage: Usage }
	| { type: "error"; error: Error };

interface RpcMessage {
	id?: number | string;
	method?: string;
	params?: Record<string, unknown>;
	result?: Record<string, unknown>;
	error?: { code?: number; message?: string };
}

const textOf = (content: string | ReadonlyArray<{ type: string; text?: string }>): string =>
	typeof content === "string" ? content : content.map(part => (part.type === "text" ? (part.text ?? "") : `[${part.type}]`)).join("\n");

/**
 * omp and Claude Code expand `@path` in a prompt to the content of that file, even with every tool off, and run
 * a leading `/command`. The full-width at sign reads the same to the model but names no file; the label takes the start.
 */
const safePrompt = (label: string, text: string): string => `${label}:\n${text.replaceAll("@", "＠")}`;

function renderTranscript(messages: readonly Message[]): string {
	return messages
		.map(message => {
			if (message.role === "user") return `[user]\n${textOf(message.content)}`;
			if (message.role === "toolResult") {
				return `[result of ${message.toolName}${message.isError ? ", failed" : ""}]\n${textOf(message.content)}`;
			}
			const parts = message.content.flatMap(part => {
				if (part.type === "text") return [part.text];
				if (part.type === "toolCall") return [`(called ${part.name} with ${JSON.stringify(part.arguments)})`];
				return [];
			});
			return `[assistant]\n${parts.join("\n")}`;
		})
		.join("\n\n");
}

/** Messages the model has not answered yet: everything after the last assistant message. */
function unanswered(messages: readonly Message[]): { results: ToolResultMessage[]; text: string } {
	const tail = messages.slice(messages.findLastIndex(message => message.role === "assistant") + 1);
	return {
		results: tail.filter(message => message.role === "toolResult"),
		text: tail
			.filter(message => message.role === "user")
			.map(message => textOf(message.content))
			.join("\n\n"),
	};
}

function toUsage(raw: unknown): Usage {
	const usage = emptyUsage();
	if (raw === null || typeof raw !== "object") return usage;
	const value = (key: string): number => {
		const found = (raw as Record<string, unknown>)[key];
		return typeof found === "number" ? found : 0;
	};
	usage.input = value("inputTokens");
	usage.output = value("outputTokens");
	usage.cacheRead = value("cachedReadTokens");
	usage.cacheWrite = value("cachedWriteTokens");
	usage.totalTokens = usage.input + usage.output + usage.cacheRead + usage.cacheWrite;
	return usage;
}

const isAuthProblem = (error: Error): boolean =>
	error instanceof AuthRequiredError || /\b401\b|api key|credential|log ?in|sign ?in/i.test(error.message);

const explain = (error: Error, profile: AcpAgentProfile): string => {
	const cause = error.message.replace(/^Internal error: /, "");
	return isAuthProblem(error) ? `${cause} (${profile.name} may not be signed in: ${profile.signInHint})` : cause;
};

async function* readText(stream: ReadableStream<Uint8Array>): AsyncGenerator<string> {
	const reader = stream.getReader();
	const decoder = new TextDecoder();
	for (let part = await reader.read(); !part.done; part = await reader.read()) yield decoder.decode(part.value, { stream: true });
}

/** One agent process holding one conversation. */
class AcpAgent {
	/** The tool call handed to the harness whose result the agent is waiting for. */
	awaiting: string | undefined;
	busy = false;
	closed = false;
	/** Last context figures the agent reported. */
	context: Usage["context"];
	readonly model: string;
	/** Reasoning level asked for; unset leaves it to the agent. */
	readonly level: string | undefined;
	idle: ReturnType<typeof setTimeout> | undefined;
	readonly #profile: AcpAgentProfile;
	readonly #launch: AcpLaunchContext;
	readonly #process: Bun.Subprocess<"pipe", "pipe", "pipe">;
	readonly #dir: string;
	readonly #tools: readonly Tool[];
	readonly #requests = new Map<number, { resolve: (result: Record<string, unknown>) => void; reject: (error: Error) => void }>();
	/** Announced calls that go to our MCP server. */
	readonly #ourCalls = new Set<string>();
	readonly #answers = new Map<string, (result: { content: unknown[]; isError: boolean }) => void>();
	readonly #items: AgentItem[] = [];
	#wake: (() => void) | undefined;
	#nextId = 0;
	#sessionId = "";
	#options: ConfigOption[] = [];
	/** Id of the message the last text belongs to; unset after a prompt or a tool call. */
	#textId: unknown;
	#announced = 0;
	#called = 0;
	#onAnnounced = new Set<() => void>();
	#stderr = "";

	constructor(profile: AcpAgentProfile, command: readonly string[], model: Model, context: Context, level?: string) {
		this.#profile = profile;
		this.model = model.id;
		this.level = level;
		this.#tools = context.tools ?? [];
		this.#dir = mkdtempSync(join(tmpdir(), "ezc-acp-"));
		this.#launch = { model: model.id, system: (context.systemPrompt ?? []).join("\n\n"), dir: this.#dir };
		const { EZC_SERVER_SECRET: _secret, ...env } = process.env;
		try {
			const { args = [], env: changes } = profile.launch(this.#launch);
			this.#process = Bun.spawn([...command, ...args], {
				cwd: this.#dir,
				env: { ...env, ...changes },
				stdin: "pipe",
				stdout: "pipe",
				stderr: "pipe",
			});
		} catch (error) {
			rmSync(this.#dir, { recursive: true, force: true });
			if ((error as NodeJS.ErrnoException).code === "ENOENT") throw new Error(`"${command[0]}" was not found. ${profile.install}`);
			throw error;
		}
		void this.#readStdout();
		void this.#readStderr();
		void this.#process.exited.then(code => this.#fail(`${profile.name} stopped (exit code ${code}). ${this.#stderr.trim()}`.trim()));
	}

	async start(mcpUrl: string, mcpToken: string): Promise<void> {
		await this.#inTime(async () => {
			await this.#initialize();
			const meta = this.#profile.sessionMeta?.(this.#launch);
			const session = await this.#request("session/new", {
				cwd: this.#dir,
				mcpServers: [
					{ type: "http", name: MCP_SERVER, url: mcpUrl, headers: [{ name: "Authorization", value: `Bearer ${mcpToken}` }] },
				],
				...(meta ? { _meta: meta } : {}),
			});
			this.#sessionId = String(session.sessionId);
			this.#options = parseConfigOptions(session.configOptions);
			const { mode } = this.#profile;
			if (mode) await this.#request("session/set_config_option", { sessionId: this.#sessionId, configId: "mode", value: mode });
			await this.#choose("model", this.model);
			if (this.level) await this.#choose("thought_level", this.level);
		});
	}

	/** Levels depend on the model, so each one is selected in turn. The session is thrown away afterwards. */
	async listModels(): Promise<AcpModelList> {
		const hidden = this.#profile.hiddenLevels ?? [];
		const levels = () =>
			(this.#option("thought_level")?.choices ?? [])
				.filter(choice => !hidden.includes(choice.id))
				.map(choice => (choice.id === "xhigh" ? { ...choice, name: "Extra high" } : choice));
		const model = this.#option("model");
		const level = this.#option("thought_level")?.currentValue;
		const current = {
			id: model?.currentValue ?? this.model,
			...(levels().some(choice => choice.id === level) ? { level } : {}),
		};
		const models: AcpModelOption[] = [];
		for (const choice of model?.choices ?? []) {
			await this.#choose("model", choice.id);
			models.push({ ...choice, levels: levels() });
		}
		return { models, current };
	}

	#option(category: string): ConfigOption | undefined {
		return this.#options.find(option => option.category === category);
	}

	/** Sets a session option; a value the agent does not offer is left alone. */
	async #choose(category: string, value: string): Promise<void> {
		const option = this.#option(category);
		if (!option || option.currentValue === value || !option.choices.some(choice => choice.id === value)) return;
		const result = await this.#request("session/set_config_option", { sessionId: this.#sessionId, configId: option.id, value });
		// Another model may offer other levels.
		this.#options = parseConfigOptions(result.configOptions);
	}

	/** No time limit once the browser is open: the user may take as long as they need. */
	async signIn(methodId: string): Promise<void> {
		await this.#inTime(() => this.#initialize());
		await this.#request("authenticate", { methodId });
	}

	async #initialize(): Promise<void> {
		await this.#request("initialize", {
			protocolVersion: 1,
			clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false },
			clientInfo: { name: "ezc-server", version: "0.1.0" },
		});
	}

	async #inTime(task: () => Promise<void>): Promise<void> {
		const timer = setTimeout(() => this.#fail(`${this.#profile.name} did not start in time.`), START_TIMEOUT_MS);
		try {
			await task();
		} finally {
			clearTimeout(timer);
		}
	}

	prompt(text: string): void {
		this.busy = true;
		this.#textId = undefined;
		this.#request("session/prompt", { sessionId: this.#sessionId, prompt: [{ type: "text", text }] }).then(
			result => this.#push({ type: "end", stopReason: String(result.stopReason), usage: toUsage(result.usage) }),
			(error: Error) => this.#push({ type: "error", error }),
		);
	}

	/** Answers the waiting tool call. `steer` is what the user wrote meanwhile; ACP has no other place for it. */
	answer(result: ToolResultMessage, steer: string): void {
		const content: unknown[] = [...result.content];
		if (steer) content.push({ type: "text", text: safePrompt("New message from the user while the tool was running", steer) });
		this.#answers.get(result.toolCallId)?.({ content, isError: result.isError });
		this.#answers.delete(result.toolCallId);
		this.awaiting = undefined;
	}

	async next(): Promise<AgentItem> {
		while (this.#items.length === 0) {
			const { promise, resolve } = Promise.withResolvers<void>();
			this.#wake = resolve;
			await promise;
		}
		return this.#items.shift()!;
	}

	async handleMcp(message: RpcMessage): Promise<Response> {
		if (message.id === undefined) return new Response(null, { status: 202 });
		const reply = (body: Record<string, unknown>) => Response.json({ jsonrpc: "2.0", id: message.id, ...body });
		switch (message.method) {
			case "initialize":
				return reply({
					result: {
						protocolVersion: message.params?.protocolVersion,
						capabilities: { tools: {} },
						serverInfo: { name: MCP_SERVER, version: "0.1.0" },
					},
				});
			case "ping":
				return reply({ result: {} });
			case "tools/list":
				return reply({
					result: { tools: this.#tools.map(tool => ({ name: tool.name, description: tool.description, inputSchema: tool.parameters })) },
				});
			case "tools/call":
				return reply({ result: await this.#callTool(message.params ?? {}) });
			default:
				return reply({ error: { code: -32601, message: `Unknown method ${message.method}` } });
		}
	}

	close(): void {
		if (this.closed) return;
		this.closed = true;
		clearTimeout(this.idle);
		this.#process.kill();
		for (const { reject } of this.#requests.values()) reject(this.#stopped());
		this.#requests.clear();
		for (const answer of this.#answers.values()) answer({ content: [{ type: "text", text: "The run was stopped." }], isError: true });
		this.#answers.clear();
		this.#push({ type: "error", error: this.#stopped() });
		rmSync(this.#dir, { recursive: true, force: true });
	}

	async #callTool(params: Record<string, unknown>): Promise<{ content: unknown[]; isError: boolean }> {
		await this.#textBefore(++this.#called);
		const id = `acp_${crypto.randomUUID()}`;
		const { promise, resolve } = Promise.withResolvers<{ content: unknown[]; isError: boolean }>();
		this.#answers.set(id, resolve);
		this.#push({
			type: "tool",
			call: { type: "toolCall", id, name: String(params.name), arguments: (params.arguments ?? {}) as Record<string, unknown> },
		});
		return promise;
	}

	/** Text comes over stdout and tool calls over HTTP: wait until stdout has announced this call too. */
	async #textBefore(call: number): Promise<void> {
		if (this.#announced >= call) return;
		const { promise, resolve } = Promise.withResolvers<void>();
		const check = () => {
			if (this.#announced >= call) resolve();
		};
		this.#onAnnounced.add(check);
		const timer = setTimeout(resolve, ORDER_WAIT_MS);
		await promise;
		clearTimeout(timer);
		this.#onAnnounced.delete(check);
	}

	#push(item: AgentItem): void {
		this.#items.push(item);
		this.#wake?.();
		this.#wake = undefined;
	}

	#fail(message: string): void {
		if (this.closed) return;
		this.#push({ type: "error", error: new Error(message) });
		this.close();
	}

	#stopped(): Error {
		return new Error(`${this.#profile.name} was stopped.`);
	}

	#send(message: Record<string, unknown>): void {
		if (this.closed) return;
		this.#process.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
		void this.#process.stdin.flush();
	}

	#request(method: string, params: Record<string, unknown>): Promise<Record<string, unknown>> {
		if (this.closed) return Promise.reject(this.#stopped());
		const id = ++this.#nextId;
		const { promise, resolve, reject } = Promise.withResolvers<Record<string, unknown>>();
		this.#requests.set(id, { resolve, reject });
		this.#send({ id, method, params });
		return promise;
	}

	async #readStdout(): Promise<void> {
		let buffer = "";
		for await (const chunk of readText(this.#process.stdout)) {
			buffer += chunk;
			const lines = buffer.split("\n");
			buffer = lines.pop() ?? "";
			for (const line of lines) {
				if (!line.trim()) continue;
				let message: RpcMessage;
				try {
					message = JSON.parse(line) as RpcMessage;
				} catch {
					continue; // not a protocol line
				}
				this.#onMessage(message);
			}
		}
	}

	async #readStderr(): Promise<void> {
		for await (const chunk of readText(this.#process.stderr)) this.#stderr = (this.#stderr + chunk).slice(-500);
	}

	#onMessage(message: RpcMessage): void {
		if (message.method === undefined) {
			const request = this.#requests.get(Number(message.id));
			this.#requests.delete(Number(message.id));
			if (message.error) {
				const text = message.error.message ?? `${this.#profile.name} reported an error`;
				request?.reject(message.error.code === AUTH_REQUIRED ? new AuthRequiredError(text) : new Error(text));
			}
			else request?.resolve(message.result ?? {});
			return;
		}
		if (message.id !== undefined) {
			this.#send({ id: message.id, ...this.#answerRequest(message) });
			return;
		}
		if (message.method === "session/update") this.#onUpdate((message.params?.update ?? {}) as Record<string, unknown>);
	}

	#answerRequest(message: RpcMessage): Record<string, unknown> {
		if (message.method !== "session/request_permission") return { error: { code: -32601, message: "Not supported" } };
		const params = message.params as { toolCall?: { toolCallId?: string }; options?: Array<{ optionId: string; kind: string }> };
		const ours = this.#ourCalls.has(params.toolCall?.toolCallId ?? "");
		const option = params.options?.find(candidate => candidate.kind === (ours ? "allow_once" : "reject_once"));
		return { result: { outcome: option ? { outcome: "selected", optionId: option.optionId } : { outcome: "cancelled" } } };
	}

	#onUpdate(update: Record<string, unknown>): void {
		const content = update.content as { type?: string; text?: string } | undefined;
		if (update.sessionUpdate === "agent_message_chunk" && content?.text) {
			// Codex may send several messages in a row, each with its own id and nothing between them.
			const separate = this.#textId !== undefined && this.#textId !== update.messageId;
			this.#textId = update.messageId;
			this.#push({ type: "text", text: separate ? `\n\n${content.text}` : content.text });
		}
		else if (update.sessionUpdate === "agent_thought_chunk" && content?.text) this.#push({ type: "thinking", text: content.text });
		else if (update.sessionUpdate === "tool_call") {
			if (this.#profile.isServerLookup?.(update)) {
				// No MCP `tools/call` follows, so it must not count as announced.
				this.#textId = undefined;
				return;
			}
			if (!this.#profile.isOurTool(update)) {
				// The lock-down failed us (a changed agent): never let it act on this machine.
				this.#fail(`${this.#profile.name} tried to use its own tool "${String(update.name ?? update.title)}", which is not allowed.`);
				return;
			}
			this.#ourCalls.add(String(update.toolCallId));
			this.#textId = undefined;
			this.#announced++;
			for (const check of this.#onAnnounced) check();
		} else if (update.sessionUpdate === "usage_update") {
			const { used, size } = update;
			if (typeof used === "number" && typeof size === "number" && used >= 0 && size > 0) this.context = { used, size };
		}
	}
}

export function createAcpProvider(profile: AcpAgentProfile, options: AcpProviderOptions = {}): AcpProvider {
	const command = options.command ?? profile.command;
	const idleMs = options.idleMs ?? IDLE_MS;
	const agents = new Map<string, AcpAgent>();
	/** MCP bearer token → the agent process that owns it. */
	const tokens = new Map<string, AcpAgent>();
	let server: Bun.Server<undefined> | undefined;

	const mcpUrl = (): string => {
		server ??= Bun.serve({
			hostname: "127.0.0.1",
			port: 0,
			idleTimeout: 0,
			async fetch(request) {
				const agent = tokens.get(request.headers.get("authorization")?.replace(/^Bearer /, "") ?? "");
				if (!agent) return new Response(null, { status: 401 });
				if (request.method !== "POST") return new Response(null, { status: 405 });
				return agent.handleMcp((await request.json()) as RpcMessage);
			},
		});
		return `http://127.0.0.1:${server.port}/mcp`;
	};

	const drop = (key: string, agent: AcpAgent): void => {
		agent.close();
		for (const [token, owner] of tokens) if (owner === agent) tokens.delete(token);
		if (agents.get(key) === agent) agents.delete(key);
	};

	/** A started process, registered under `key`. */
	const launch = async (key: string, model: Model, context: Context, level?: string, signal?: AbortSignal): Promise<AcpAgent> => {
		const agent = new AcpAgent(profile, command, model, context, level);
		const token = crypto.randomUUID() + crypto.randomUUID();
		agents.set(key, agent);
		tokens.set(token, agent);
		const onAbort = () => drop(key, agent);
		signal?.addEventListener("abort", onAbort, { once: true });
		try {
			await agent.start(mcpUrl(), token);
			return agent;
		} catch (error) {
			// A process that died says why in its queue; the request only knows that it was cut off.
			const failure = agent.closed && !signal?.aborted ? await agent.next() : undefined;
			drop(key, agent);
			throw failure?.type === "error" ? failure.error : error;
		} finally {
			signal?.removeEventListener("abort", onAbort);
		}
	};

	/** The process to read the next message from, already prompted or answered. */
	const advance = async (key: string, model: Model, context: Context, level?: string, signal?: AbortSignal): Promise<AcpAgent> => {
		const { results, text } = unanswered(context.messages);
		const current = agents.get(key);
		if (current && !current.closed) {
			const result = results.find(candidate => candidate.toolCallId === current.awaiting);
			if (current.awaiting !== undefined && result) {
				current.answer(result, text);
				return current;
			}
			// Another model or level gets a new process, which reads the conversation as text.
			if (!current.busy && results.length === 0 && text && current.model === model.id && current.level === level) {
				current.prompt(safePrompt("User message", text));
				return current;
			}
		}
		if (current) drop(key, current);

		const agent = await launch(key, model, context, level, signal);
		agent.prompt(
			context.messages.length > 1
				? safePrompt("The conversation so far. Continue it from the last entry", renderTranscript(context.messages))
				: safePrompt("User message", text),
		);
		return agent;
	};

	const run = async (model: Model, context: Context, streamOptions: SimpleStreamOptions, out: AssistantMessageEventStreamImpl) => {
		const { signal } = streamOptions;
		const key = streamOptions.sessionId ?? "default";
		const startedAt = Date.now();
		const draft: AssistantMessage = {
			role: "assistant",
			content: [],
			api: model.api,
			provider: model.provider,
			model: model.id,
			usage: emptyUsage(),
			stopReason: "stop",
			timestamp: startedAt,
		};
		let agent: AcpAgent | undefined;
		const onAbort = () => {
			if (agent) drop(key, agent);
		};
		const finish = (stopReason: "stop" | "length" | "toolUse") => {
			closeBlock();
			draft.stopReason = stopReason;
			draft.duration = Date.now() - startedAt;
			out.push({ type: "done", reason: stopReason, message: draft });
		};
		const closeBlock = () => {
			const contentIndex = draft.content.length - 1;
			const block = draft.content[contentIndex];
			if (block?.type === "text") out.push({ type: "text_end", contentIndex, content: block.text, partial: draft });
			if (block?.type === "thinking") out.push({ type: "thinking_end", contentIndex, content: block.thinking, partial: draft });
		};
		signal?.addEventListener("abort", onAbort, { once: true });
		try {
			signal?.throwIfAborted();
			agent = await advance(key, model, context, streamOptions.reasoning, signal);
			clearTimeout(agent.idle);
			out.push({ type: "start", partial: draft });
			while (true) {
				const item = await agent.next();
				if (item.type === "error") throw item.error;
				if (item.type === "end") {
					agent.busy = false;
					if (item.stopReason !== "end_turn" && item.stopReason !== "max_tokens") {
						throw new Error(`The model stopped early (${item.stopReason}).`);
					}
					draft.usage = item.usage;
					if (agent.context) draft.usage.context = agent.context;
					finish(item.stopReason === "max_tokens" ? "length" : "stop");
					return;
				}
				if (item.type === "tool") {
					agent.awaiting = item.call.id;
					closeBlock();
					const contentIndex = draft.content.push(item.call) - 1;
					out.push({ type: "toolcall_start", contentIndex, partial: draft });
					out.push({ type: "toolcall_end", contentIndex, toolCall: item.call, partial: draft });
					draft.stopReason = "toolUse";
					if (agent.context) draft.usage.context = agent.context;
					draft.duration = Date.now() - startedAt;
					out.push({ type: "done", reason: "toolUse", message: draft });
					return;
				}
				let block = draft.content.at(-1);
				if (block?.type !== item.type) {
					closeBlock();
					block = item.type === "text" ? { type: "text", text: "" } : { type: "thinking", thinking: "" };
					const contentIndex = draft.content.push(block) - 1;
					out.push({ type: item.type === "text" ? "text_start" : "thinking_start", contentIndex, partial: draft });
				}
				const contentIndex = draft.content.length - 1;
				if (block.type === "text") {
					block.text += item.text;
					out.push({ type: "text_delta", contentIndex, delta: item.text, partial: draft });
				} else if (block.type === "thinking") {
					block.thinking += item.text;
					out.push({ type: "thinking_delta", contentIndex, delta: item.text, partial: draft });
				}
			}
		} catch (error) {
			if (agent) drop(key, agent);
			const aborted = signal?.aborted === true;
			draft.stopReason = aborted ? "aborted" : "error";
			// An agent may repeat a provider error as if the model had said it.
			if (!aborted) draft.content = [];
			const cause = error instanceof Error ? error : new Error(String(error));
			draft.errorMessage = aborted ? "Request was aborted" : explain(cause, profile);
			if (!aborted && isAuthProblem(cause)) options.onAuthRequired?.();
			draft.duration = Date.now() - startedAt;
			out.push({ type: "error", reason: draft.stopReason, error: draft });
		} finally {
			signal?.removeEventListener("abort", onAbort);
			const used = agent;
			if (used && !used.closed) used.idle = setTimeout(() => drop(key, used), idleMs);
		}
	};

	return {
		stream(model, context, streamOptions = {}): AssistantMessageEventStream {
			const out = new AssistantMessageEventStreamImpl();
			void run(model, context, streamOptions, out);
			return out;
		},
		async signIn(signal) {
			if (!profile.signIn) throw new Error(`${profile.name} has no sign-in of its own.`);
			signal.throwIfAborted();
			const agent = new AcpAgent(profile, command, createAcpModel(profile, "default"), { messages: [] });
			const onAbort = () => agent.close();
			signal.addEventListener("abort", onAbort, { once: true });
			try {
				await agent.signIn(profile.signIn.methodId);
			} finally {
				signal.removeEventListener("abort", onAbort);
				agent.close();
			}
		},
		async listModels(model) {
			const key = "model list";
			try {
				// Codex refuses a session without instructions.
				const agent = await launch(key, model, { systemPrompt: ["Wait for instructions."], messages: [] });
				try {
					return await agent.listModels();
				} finally {
					drop(key, agent);
				}
			} catch (error) {
				if (error instanceof Error && isAuthProblem(error)) options.onAuthRequired?.();
				throw error;
			}
		},
		size: () => agents.size,
		close() {
			for (const [key, agent] of agents) drop(key, agent);
			server?.stop(true);
			server = undefined;
		},
	};
}
