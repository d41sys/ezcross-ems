/**
 * Test fixtures for ezc-harness: a scripted model stream. The in-memory FastAPI
 * stand-in lives in `src/ems/fixture-backend.ts` (the eval command uses it too).
 * No network, no provider.
 */

import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	type AssistantMessage,
	AssistantMessageEventStreamImpl,
	type Context,
	emptyUsage,
	type Model,
	type StreamFn,
	type ToolCall,
} from "@ezcross/ezc-ai";

/** Token usage one scripted reply reports; cache tokens are billed apart from `input`. */
export interface ScriptTokens {
	input: number;
	output: number;
	cacheRead?: number;
	cacheWrite?: number;
}

export type ScriptStep =
	| { text: string; tokens?: ScriptTokens }
	| { calls: Array<{ name: string; arguments: Record<string, unknown> }>; tokens?: ScriptTokens };

export interface ScriptedModel {
	model: Model;
	streamFn: StreamFn;
	/** Context the model saw on each request. */
	seen: Context[];
	remaining(): number;
}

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

/** Each request consumes the next step; an exhausted script answers "done". */
export function scriptedModel(steps: ScriptStep[], model: Model = TEST_MODEL): ScriptedModel {
	const queue = [...steps];
	const seen: Context[] = [];
	let callNo = 0;
	const streamFn: StreamFn = (_model, context) => {
		seen.push({ ...context, messages: structuredClone(context.messages) });
		const step = queue.shift() ?? { text: "done" };
		const usage = emptyUsage();
		usage.input = step.tokens?.input ?? 0;
		usage.output = step.tokens?.output ?? 0;
		usage.cacheRead = step.tokens?.cacheRead ?? 0;
		usage.cacheWrite = step.tokens?.cacheWrite ?? 0;
		const content: AssistantMessage["content"] =
			"text" in step
				? [{ type: "text", text: step.text }]
				: step.calls.map((call): ToolCall => ({ type: "toolCall", id: `call-${++callNo}`, name: call.name, arguments: call.arguments }));
		const message: AssistantMessage = {
			role: "assistant",
			content,
			api: model.api,
			provider: model.provider,
			model: model.id,
			usage,
			stopReason: "text" in step ? "stop" : "toolUse",
			timestamp: Date.now(),
		};
		const stream = new AssistantMessageEventStreamImpl();
		queueMicrotask(() => {
			stream.push({ type: "start", partial: { ...message, content: [] } });
			stream.push({ type: "done", reason: message.stopReason as "stop" | "toolUse", message });
		});
		return stream;
	};
	return { model, streamFn, seen, remaining: () => queue.length };
}

export function tempSessionFile(name = "session.jsonl"): string {
	return join(mkdtempSync(join(tmpdir(), "ezc-harness-")), name);
}
