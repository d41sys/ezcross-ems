/**
 * A loopback OpenAI-compatible server that plays the scripted perfect policies of the shipped eval
 * set (`eval-policies.ts`), so the real `ezc eval` binary can run end to end with no model API:
 *
 *   bun packages/ezc-cli/test/scripted-openai-server.ts            # prints the base URL
 *   EZC_LOCAL_BASE_URL=<url> bun packages/ezc-cli/src/main.ts eval local/scripted
 *
 * The request tells the server which case it is in (the first user message is the case prompt)
 * and which step is next (the number of assistant messages so far), so it keeps no state. It goes
 * through the real `local` provider and the real openai-chat adapter; nothing is injected into the CLI.
 */

import { readFileSync } from "node:fs";
import type { ScriptStep } from "../../ezc-harness/test/fixtures.ts";
import { type EvalCase, parseCases } from "../src/eval/cases.ts";
import { PERFECT } from "./eval-policies.ts";

export interface ScriptedServer {
	/** With the `/v1` suffix, as `EZC_LOCAL_BASE_URL` takes it. */
	baseUrl: string;
	/** Bodies of the chat completion requests, in order. */
	chatBodies: Array<Record<string, unknown>>;
	stop(): void;
}

interface ChatMessage {
	role: string;
	content?: string | Array<{ type: string; text?: string }> | null;
}

const textOf = (content: ChatMessage["content"]): string =>
	typeof content === "string" ? content : (content ?? []).map(part => (part.type === "text" ? (part.text ?? "") : "")).join("");

function sse(...chunks: unknown[]): Response {
	const body = `${chunks.map(chunk => `data: ${JSON.stringify(chunk)}\n\n`).join("")}data: [DONE]\n\n`;
	return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

function reply(step: ScriptStep, callBase: number): Response {
	const usage = { choices: [], usage: { prompt_tokens: 100, completion_tokens: 20, total_tokens: 120 } };
	if ("text" in step) {
		return sse(
			{ choices: [{ index: 0, delta: { role: "assistant", content: step.text }, finish_reason: null }] },
			{ choices: [{ index: 0, delta: {}, finish_reason: "stop" }] },
			usage,
		);
	}
	return sse(
		{
			choices: [
				{
					index: 0,
					delta: {
						role: "assistant",
						tool_calls: step.calls.map((call, index) => ({
							index,
							id: `call_${callBase}_${index}`,
							type: "function",
							function: { name: call.name, arguments: JSON.stringify(call.arguments) },
						})),
					},
					finish_reason: null,
				},
			],
		},
		{ choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }] },
		usage,
	);
}

export function startScriptedServer(
	cases: readonly EvalCase[],
	table: Record<string, ScriptStep[]> = PERFECT,
	model = "scripted",
): ScriptedServer {
	const idByPrompt = new Map(cases.map(testCase => [testCase.prompt, testCase.id]));
	const chatBodies: Array<Record<string, unknown>> = [];
	const server = Bun.serve({
		hostname: "127.0.0.1",
		port: Number(process.env.PORT ?? 0),
		async fetch(request) {
			const { pathname } = new URL(request.url);
			if (pathname === "/v1/models") return Response.json({ data: [{ id: model }] });
			if (pathname !== "/v1/chat/completions") return new Response("not found", { status: 404 });
			const body = (await request.json()) as { messages: ChatMessage[] };
			chatBodies.push(body);
			const prompt = textOf(body.messages.find(message => message.role === "user")?.content);
			const id = idByPrompt.get(prompt);
			if (id === undefined) return new Response(`no scripted policy for: ${prompt}`, { status: 500 });
			const done = body.messages.filter(message => message.role === "assistant").length;
			return reply((table[id] ?? [])[done] ?? { text: "done" }, done);
		},
	});
	return { baseUrl: `http://127.0.0.1:${server.port}/v1`, chatBodies, stop: () => server.stop(true) };
}

if (import.meta.main) {
	const set = new URL("../evals/forecast-v1.jsonl", import.meta.url).pathname;
	const server = startScriptedServer(parseCases(readFileSync(set, "utf8"), set));
	console.log(server.baseUrl);
}
