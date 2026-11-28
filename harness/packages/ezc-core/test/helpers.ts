/**
 * Shared fixtures for ezc-core conformance tests.
 * Own builders — not derived from omp test helpers line structure.
 */

import type {
	AssistantMessage,
	Message,
	StreamFn,
	Usage,
	UserMessage,
} from "@ezcross/ezc-ai";
import { emptyUsage } from "@ezcross/ezc-ai";
import type {
	AgentContext,
	AgentEvent,
	AgentLoopConfig,
	AgentMessage,
	AgentTool,
	AgentToolResult,
} from "@ezcross/ezc-core";
import { agentLoop, agentLoopContinue } from "@ezcross/ezc-core";
import { Type, type TSchema } from "@sinclair/typebox";
import { createMockModel, type MockHandler, type MockModelHandle } from "./mock.ts";

export function userTurn(text: string): UserMessage {
	return { role: "user", content: text, timestamp: Date.now() };
}

export function assistantTurn(
	blocks: AssistantMessage["content"],
	stop: AssistantMessage["stopReason"] = "stop",
): AssistantMessage {
	return {
		role: "assistant",
		content: blocks,
		api: "mock",
		provider: "mock",
		model: "mock-model",
		usage: emptyUsage(),
		stopReason: stop,
		timestamp: Date.now(),
	};
}

export function createUsage(): Usage {
	return emptyUsage();
}

/** Pass through standard LLM roles only. */
export function asLlmMessages(history: AgentMessage[]): Message[] {
	return history.filter(
		(entry): entry is Message =>
			entry.role === "user" || entry.role === "assistant" || entry.role === "toolResult",
	);
}

export function blankContext(tools: AgentTool[] = []): AgentContext {
	return { systemPrompt: [""], messages: [], tools };
}

export function promptedContext(system: string, tools: AgentTool[] = []): AgentContext {
	return { systemPrompt: [system], messages: [], tools };
}

export type LoopRun = {
	events: AgentEvent[];
	messages: AgentMessage[];
	mock: MockModelHandle;
};

export type LoopConfigOverrides = Partial<AgentLoopConfig> & {
	streamFn?: StreamFn;
};

export async function drainLoop(
	prompts: AgentMessage[],
	ctx: AgentContext,
	cfg: LoopConfigOverrides,
	script: MockHandler[] | MockModelHandle,
	signal?: AbortSignal,
): Promise<LoopRun> {
	const mock = Array.isArray(script) ? createMockModel({ responses: script }) : script;
	const { streamFn: _sf, ...loopCfg } = cfg;
	const config: AgentLoopConfig = {
		...loopCfg,
		model: cfg.model ?? mock.model,
		convertToLlm: cfg.convertToLlm ?? asLlmMessages,
	};
	const streamFn = cfg.streamFn ?? mock.stream;
	const events: AgentEvent[] = [];
	const stream = agentLoop(prompts, ctx, config, signal, streamFn);
	for await (const ev of stream) events.push(ev);
	const messages = await stream.result();
	return { events, messages, mock };
}

export async function drainContinue(
	ctx: AgentContext,
	cfg: LoopConfigOverrides,
	script: MockHandler[] | MockModelHandle,
	signal?: AbortSignal,
): Promise<LoopRun> {
	const mock = Array.isArray(script) ? createMockModel({ responses: script }) : script;
	const { streamFn: _sf, ...loopCfg } = cfg;
	const config: AgentLoopConfig = {
		...loopCfg,
		model: cfg.model ?? mock.model,
		convertToLlm: cfg.convertToLlm ?? asLlmMessages,
	};
	const events: AgentEvent[] = [];
	const stream = agentLoopContinue(ctx, config, signal, mock.stream);
	for await (const ev of stream) events.push(ev);
	const messages = await stream.result();
	return { events, messages, mock };
}

export function eventKinds(events: AgentEvent[]): string[] {
	return events.map((ev) => ev.type);
}

export function countKind(events: AgentEvent[], kind: AgentEvent["type"]): number {
	return events.filter((ev) => ev.type === kind).length;
}

export function rolesOf(messages: AgentMessage[]): string[] {
	return messages.map((m) => m.role);
}

export function lastAssistant(messages: AgentMessage[]): AssistantMessage {
	const found = [...messages].reverse().find((m) => m.role === "assistant");
	if (!found || found.role !== "assistant") {
		throw new Error("expected an assistant message in transcript");
	}
	return found;
}

export function toolResults(messages: AgentMessage[]) {
	return messages.filter((m) => m.role === "toolResult");
}

export function firstToolResultText(messages: AgentMessage[]): string {
	const tr = toolResults(messages)[0];
	if (!tr || tr.role !== "toolResult") return "";
	const block = tr.content[0];
	return block && block.type === "text" ? block.text : "";
}

export function stringSchema() {
	return Type.Object({ value: Type.String() });
}

export function pathContentSchema() {
	return Type.Object({ path: Type.String(), content: Type.String() });
}

type EchoParams = { value: string };

export function makeEchoTool(options?: {
	name?: string;
	label?: string;
	onRun?: (params: EchoParams) => void | Promise<void>;
	schema?: TSchema;
}): AgentTool {
	const schema = options?.schema ?? stringSchema();
	return {
		name: options?.name ?? "echo",
		label: options?.label ?? "Echo",
		description: "test echo",
		parameters: schema,
		async execute(_callId, params) {
			const value = (params as EchoParams).value;
			await options?.onRun?.({ value });
			return {
				content: [{ type: "text" as const, text: value }],
				details: { value },
			} satisfies AgentToolResult;
		},
	};
}

export function makeWriteTool(onRun?: (p: { path: string; content: string }) => void): AgentTool {
	return {
		name: "write",
		label: "Write",
		description: "test write",
		parameters: pathContentSchema(),
		async execute(_callId, params) {
			const p = params as { path: string; content: string };
			onRun?.(p);
			return {
				content: [{ type: "text" as const, text: "ok" }],
				details: { path: p.path },
			};
		},
	};
}

export function toolCallBlock(
	id: string,
	name: string,
	args: Record<string, unknown>,
	extra?: { incomplete?: boolean },
) {
	return {
		type: "toolCall" as const,
		id,
		name,
		arguments: args,
		...(extra?.incomplete ? { incomplete: true as const } : {}),
	};
}

export function findEvent<T extends AgentEvent["type"]>(
	events: AgentEvent[],
	type: T,
): Extract<AgentEvent, { type: T }> | undefined {
	return events.find((ev): ev is Extract<AgentEvent, { type: T }> => ev.type === type);
}

export function allEvents<T extends AgentEvent["type"]>(
	events: AgentEvent[],
	type: T,
): Array<Extract<AgentEvent, { type: T }>> {
	return events.filter((ev): ev is Extract<AgentEvent, { type: T }> => ev.type === type);
}
