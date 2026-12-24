/**
 * `omp` provider: Claude (or any model omp is signed in to) through a local `omp acp` process.
 *
 * ACP (Agent Client Protocol) talks to a whole agent, not to a model, so omp runs its own loop. To keep
 * approval, Stop, claim check and audit in the harness, omp gets no tools of its own, only ours over MCP:
 * when it calls one, the current assistant message ends with that tool call, the harness loop decides and
 * runs it, and the result answers the MCP request still waiting in omp.
 *
 * The harness transcript is the source of truth. Whenever the omp process and the transcript no longer line
 * up (Stop, a gate that ended the run, a restart, an idle process), the process is dropped and a new one gets
 * the conversation as text.
 */

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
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

export const OMP_PROVIDER = "omp";
const OMP_API = "omp-acp";
const MCP_SERVER = "ems";
/** How omp names the tools of our MCP server. */
const TOOL_PREFIX = `mcp__${MCP_SERVER}_`;
const START_TIMEOUT_MS = 60_000;
const IDLE_MS = 10 * 60_000;
/** How long an MCP call waits for its `tool_call` update, which proves all text before it has arrived. */
const ORDER_WAIT_MS = 1_000;

/**
 * `modelFallback: false`: otherwise omp answers a failed request with another vendor's model, and lab data goes
 * to a company the user did not choose. Magic keywords change the prompt behind the user's back.
 */
const OMP_CONFIG = "retry:\n  modelFallback: false\nmagicKeywords:\n  enabled: false\n";

export interface OmpAcpOptions {
	/** Command that starts omp; tests pass a fake agent. */
	command?: string[];
	/** Stop an unused omp process after this long. */
	idleMs?: number;
}

export interface OmpAcpProvider {
	stream: StreamFn;
	/** Live omp processes. */
	size(): number;
	close(): void;
}

/** Model entry for `omp/<vendor>/<id>`; limits are omp's to enforce. */
export function createOmpModel(id: string): Model {
	return {
		id,
		name: id,
		api: OMP_API,
		provider: OMP_PROVIDER,
		baseUrl: "",
		reasoning: false,
		input: ["text"],
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow: 200_000,
		maxTokens: 64_000,
	};
}

type AgentItem =
	| { type: "text" | "thinking"; text: string }
	| { type: "tool"; call: ToolCall }
	| { type: "end"; stopReason: string; usage: Usage }
	| { type: "error"; message: string };

interface RpcMessage {
	id?: number | string;
	method?: string;
	params?: Record<string, unknown>;
	result?: Record<string, unknown>;
	error?: { message?: string };
}

const textOf = (content: string | ReadonlyArray<{ type: string; text?: string }>): string =>
	typeof content === "string" ? content : content.map(part => (part.type === "text" ? (part.text ?? "") : `[${part.type}]`)).join("\n");

/**
 * omp expands `@path` in a prompt to the content of that file, even with every tool off, and runs a leading
 * `/command`. The full-width at sign reads the same to the model but names no file; the label takes the start.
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

function explain(message: string): string {
	const cause = message.replace(/^Internal error: /, "");
	return /\b401\b|api key|credential|log ?in|sign ?in/i.test(cause)
		? `${cause} (omp may not be signed in: run "omp login" in a terminal, then send again)`
		: cause;
}

async function* readText(stream: ReadableStream<Uint8Array>): AsyncGenerator<string> {
	const reader = stream.getReader();
	const decoder = new TextDecoder();
	for (let part = await reader.read(); !part.done; part = await reader.read()) yield decoder.decode(part.value, { stream: true });
}

/** One `omp acp` process holding one conversation. */
class OmpAgent {
	/** The tool call handed to the harness whose result omp is waiting for. */
	awaiting: string | undefined;
	busy = false;
	closed = false;
	idle: ReturnType<typeof setTimeout> | undefined;
	readonly #process: Bun.Subprocess<"pipe", "pipe", "pipe">;
	readonly #dir: string;
	readonly #tools: readonly Tool[];
	readonly #requests = new Map<number, { resolve: (result: Record<string, unknown>) => void; reject: (error: Error) => void }>();
	readonly #toolNames = new Map<string, string>();
	readonly #answers = new Map<string, (result: { content: unknown[]; isError: boolean }) => void>();
	readonly #items: AgentItem[] = [];
	#wake: (() => void) | undefined;
	#nextId = 0;
	#sessionId = "";
	#announced = 0;
	#called = 0;
	#onAnnounced = new Set<() => void>();
	#stderr = "";

	constructor(command: readonly string[], model: Model, context: Context) {
		this.#tools = context.tools ?? [];
		this.#dir = mkdtempSync(join(tmpdir(), "ezc-omp-"));
		const config = join(this.#dir, "omp.yml");
		writeFileSync(config, OMP_CONFIG);
		const { EZC_SERVER_SECRET: _secret, ...env } = process.env;
		try {
			this.#process = Bun.spawn(
				[
					...command,
					"acp",
					// None of omp's own tools, and none of the user's extensions, memories, rules or context files.
					"--no-tools",
					"--no-lsp",
					"--no-skills",
					"--no-rules",
					"--no-context-files",
					"--no-session",
					"--no-title",
					"--offline",
					// The harness asks the user; omp only has to confirm that the call is one of ours.
					"--approval-mode",
					"always-ask",
					"--thinking",
					"medium",
					"--config",
					config,
					"--model",
					model.id,
					"--system-prompt",
					(context.systemPrompt ?? []).join("\n\n"),
				],
				// No timeout: a tool call may wait for the user's approval for as long as it takes.
				{ cwd: this.#dir, env: { ...env, OMP_MCP_TIMEOUT_MS: "0" }, stdin: "pipe", stdout: "pipe", stderr: "pipe" },
			);
		} catch (error) {
			rmSync(this.#dir, { recursive: true, force: true });
			if ((error as NodeJS.ErrnoException).code === "ENOENT") {
				throw new Error(`"${command[0]}" was not found. Install omp and sign in, or set EZC_MODEL to another model.`);
			}
			throw error;
		}
		void this.#readStdout();
		void this.#readStderr();
		void this.#process.exited.then(code => this.#fail(`omp stopped (exit code ${code}). ${this.#stderr.trim()}`.trim()));
	}

	async start(mcpUrl: string, mcpToken: string): Promise<void> {
		const timer = setTimeout(() => this.#fail("omp did not start in time."), START_TIMEOUT_MS);
		try {
			await this.#request("initialize", {
				protocolVersion: 1,
				clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false },
				clientInfo: { name: "ezc-server", version: "0.1.0" },
			});
			const session = await this.#request("session/new", {
				cwd: this.#dir,
				mcpServers: [
					{ type: "http", name: MCP_SERVER, url: mcpUrl, headers: [{ name: "Authorization", value: `Bearer ${mcpToken}` }] },
				],
			});
			this.#sessionId = String(session.sessionId);
		} finally {
			clearTimeout(timer);
		}
	}

	prompt(text: string): void {
		this.busy = true;
		this.#request("session/prompt", { sessionId: this.#sessionId, prompt: [{ type: "text", text }] }).then(
			result => this.#push({ type: "end", stopReason: String(result.stopReason), usage: toUsage(result.usage) }),
			(error: Error) => this.#push({ type: "error", message: error.message }),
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
		for (const { reject } of this.#requests.values()) reject(new Error("omp was stopped."));
		this.#requests.clear();
		for (const answer of this.#answers.values()) answer({ content: [{ type: "text", text: "The run was stopped." }], isError: true });
		this.#answers.clear();
		this.#push({ type: "error", message: "omp was stopped." });
		rmSync(this.#dir, { recursive: true, force: true });
	}

	async #callTool(params: Record<string, unknown>): Promise<{ content: unknown[]; isError: boolean }> {
		await this.#textBefore(++this.#called);
		const id = `omp_${crypto.randomUUID()}`;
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
		this.#push({ type: "error", message });
		this.close();
	}

	#send(message: Record<string, unknown>): void {
		if (this.closed) return;
		this.#process.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
		void this.#process.stdin.flush();
	}

	#request(method: string, params: Record<string, unknown>): Promise<Record<string, unknown>> {
		if (this.closed) return Promise.reject(new Error("omp was stopped."));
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
			if (message.error) request?.reject(new Error(message.error.message ?? "omp reported an error"));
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
		const ours = this.#toolNames.get(params.toolCall?.toolCallId ?? "")?.startsWith(TOOL_PREFIX);
		const option = params.options?.find(candidate => candidate.kind === (ours ? "allow_once" : "reject_once"));
		return { result: { outcome: option ? { outcome: "selected", optionId: option.optionId } : { outcome: "cancelled" } } };
	}

	#onUpdate(update: Record<string, unknown>): void {
		const content = update.content as { type?: string; text?: string } | undefined;
		if (update.sessionUpdate === "agent_message_chunk" && content?.text) this.#push({ type: "text", text: content.text });
		else if (update.sessionUpdate === "agent_thought_chunk" && content?.text) this.#push({ type: "thinking", text: content.text });
		else if (update.sessionUpdate === "tool_call") {
			const name = String(update.name ?? update.title);
			if (!name.startsWith(TOOL_PREFIX)) {
				// `--no-tools` failed us (a changed omp): never let it act on this machine.
				this.#fail(`omp tried to use its own tool "${name}", which is not allowed.`);
				return;
			}
			this.#toolNames.set(String(update.toolCallId), name);
			this.#announced++;
			for (const check of this.#onAnnounced) check();
		}
	}
}

export function createOmpAcpProvider(options: OmpAcpOptions = {}): OmpAcpProvider {
	const command = options.command ?? ["omp"];
	const idleMs = options.idleMs ?? IDLE_MS;
	const agents = new Map<string, OmpAgent>();
	/** MCP bearer token → the omp process that owns it. */
	const tokens = new Map<string, OmpAgent>();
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

	const drop = (key: string, agent: OmpAgent): void => {
		agent.close();
		for (const [token, owner] of tokens) if (owner === agent) tokens.delete(token);
		if (agents.get(key) === agent) agents.delete(key);
	};

	/** The process to read the next message from, already prompted or answered. */
	const advance = async (key: string, model: Model, context: Context, signal?: AbortSignal): Promise<OmpAgent> => {
		const { results, text } = unanswered(context.messages);
		const current = agents.get(key);
		if (current && !current.closed) {
			const result = results.find(candidate => candidate.toolCallId === current.awaiting);
			if (current.awaiting !== undefined && result) {
				current.answer(result, text);
				return current;
			}
			if (!current.busy && results.length === 0 && text) {
				current.prompt(safePrompt("User message", text));
				return current;
			}
		}
		if (current) drop(key, current);

		const agent = new OmpAgent(command, model, context);
		const token = crypto.randomUUID() + crypto.randomUUID();
		agents.set(key, agent);
		tokens.set(token, agent);
		const onAbort = () => drop(key, agent);
		signal?.addEventListener("abort", onAbort, { once: true });
		try {
			await agent.start(mcpUrl(), token);
		} catch (error) {
			// A process that died says why in its queue; the request only knows that it was cut off.
			const failure = agent.closed && !signal?.aborted ? await agent.next() : undefined;
			drop(key, agent);
			throw failure?.type === "error" ? new Error(failure.message) : error;
		} finally {
			signal?.removeEventListener("abort", onAbort);
		}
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
		let agent: OmpAgent | undefined;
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
			agent = await advance(key, model, context, signal);
			clearTimeout(agent.idle);
			out.push({ type: "start", partial: draft });
			while (true) {
				const item = await agent.next();
				if (item.type === "error") throw new Error(item.message);
				if (item.type === "end") {
					agent.busy = false;
					if (item.stopReason !== "end_turn" && item.stopReason !== "max_tokens") {
						throw new Error(`The model stopped early (${item.stopReason}).`);
					}
					draft.usage = item.usage;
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
			// omp repeats a provider error as if the model had said it.
			if (!aborted) draft.content = [];
			draft.errorMessage = aborted ? "Request was aborted" : explain(error instanceof Error ? error.message : String(error));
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
		size: () => agents.size,
		close() {
			for (const [key, agent] of agents) drop(key, agent);
			server?.stop(true);
			server = undefined;
		},
	};
}
