#!/usr/bin/env bun
/**
 * Runs EU-law questions through the shipped CLI session (`createCliSession`: system prompt, built-in
 * extensions, `search_eu_law`) against a backend URL, one fresh session per question at temperature 0.
 * Written for ragkit's end-to-end study (`docs/agent_eval_protocol.md` in d41sys/ragkit); the backend
 * there is a stand-in for `POST /regulation/search`, the model is a `local/<id>` Ollama model.
 *
 *   EZC_LOCAL_BASE_URL=http://localhost:21434/v1 bun src/eval/eu-law-run.ts \
 *     --questions q.jsonl --num-ctx 32768 --backend http://127.0.0.1:8101/api/v1 --model local/qwen3.6:27b --out A.jsonl
 *
 * `--questions`: JSONL of `{"id": "...", "q": "..."}`. `--out`: one JSON record per question with the
 * whole transcript; ids already in it are skipped, except failed ones (an error or no answer) when `--redo-failed`.
 */

import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { buildOpenAIChatParams, discoverLocalModels, type Model, resolveLocalBaseUrl, type StreamFn, streamSimple } from "@ezcross/ezc-ai";
import { createBackendClient, type Approver } from "@ezcross/ezc-harness";
import { flagBool, flagString, parseArgv, parseModelRef } from "../args.ts";
import { DEFAULT_SYSTEM_PROMPT, createCliSession } from "../session-factory.ts";
import { atTemperature } from "./run.ts";

interface Question {
	id: string;
	q: string;
}

const flags = parseArgv(["run", ...process.argv.slice(2)]).flags;
const need = (name: string): string => {
	const value = flagString(flags, name);
	if (!value) throw new Error(`missing --${name}`);
	return value;
};

const questionsPath = need("questions");
const outPath = need("out");
const backendUrl = need("backend");
const modelRef = need("model");
const numCtx = Number(need("num-ctx")); // the server-side context of the model, for the truncation guard
const timeoutSeconds = Number(flagString(flags, "timeout") ?? 1800);
const workers = Number(flagString(flags, "workers") ?? 1);
const only = flagString(flags, "only")?.split(",");
const limit = flagString(flags, "limit") ? Number(flagString(flags, "limit")) : undefined;

const { provider, id: modelId } = parseModelRef(modelRef);
if (provider !== "local") throw new Error("this driver runs local/<id> models only");
const baseUrl = resolveLocalBaseUrl();
const model: Model | undefined = (await discoverLocalModels({ baseUrl })).find(entry => entry.id === modelId);
if (!model) throw new Error(`the local server at ${baseUrl} does not serve ${modelId}`);

const questions: Question[] = readFileSync(questionsPath, "utf8")
	.split("\n")
	.filter(line => line.trim())
	.map(line => JSON.parse(line) as Question);

const done = new Map<string, { final_text: string; error?: string }>();
if (existsSync(outPath)) {
	for (const line of readFileSync(outPath, "utf8").split("\n").filter(l => l.trim())) {
		const record = JSON.parse(line) as { id: string; final_text: string; error?: string };
		done.set(record.id, record);
	}
}
const redoFailed = flagBool(flags, "redo-failed");
const todo = questions
	.filter(question => !only || only.includes(question.id))
	.filter(question => {
		const previous = done.get(question.id);
		return !previous || (redoFailed && (Boolean(previous.error) || !previous.final_text));
	})
	.slice(0, limit);

const approveAll: Approver = async () => ({ approved: true, approver: "eval:approve" });
/**
 * Ollama cuts a prompt that does not fit `num_ctx` without an error. A call is refused as truncated when
 * its prompt filled the context, when prompt + completion did, or when the prompt has less than 0.8 of
 * the tokens its size implies (5.2 characters per token is what the qwen tokenizer gives on the corpus).
 */
const CHARS_PER_TOKEN = 5.2;
function truncationProblem(promptTokens: number, completionTokens: number, chars: number): string | undefined {
	if (promptTokens === 0) return "no prompt token count in the reply";
	if (promptTokens >= numCtx - 8) return `prompt of ${promptTokens} tokens fills num_ctx ${numCtx}`;
	if (promptTokens + completionTokens >= numCtx) return `prompt + completion (${promptTokens + completionTokens}) fill num_ctx ${numCtx}`;
	if (promptTokens < (0.8 * chars) / CHARS_PER_TOKEN) return `prompt of ${promptTokens} tokens is below 0.8 x ${Math.round(chars / CHARS_PER_TOKEN)} expected from ${chars} characters`;
	return undefined;
}

let requestChars: number[] = [];
const stream: StreamFn = atTemperature((m, context, options) => {
	const params = buildOpenAIChatParams(m, context, options);
	requestChars.push(JSON.stringify(params.messages).length + JSON.stringify(params.tools ?? []).length);
	// Bun's fetch gives up after about 5 minutes without response headers; a prompt that waits in
	// Ollama's queue or prefills 50 k tokens must not fail for that. The per-question timeout still applies.
	const patient = (input: string, init: RequestInit) => fetch(input, { ...init, timeout: false } as RequestInit);
	return streamSimple(m, context, { ...options, fetch: patient });
}, 0);
const sessionDir = mkdtempSync(join(tmpdir(), "eu-law-eval-"));

async function runOne(question: Question): Promise<Record<string, unknown>> {
	const session = await createCliSession({
		model: model!,
		apiKey: "",
		streamFn: stream,
		sessionFile: join(sessionDir, `${question.id}.jsonl`),
		backend: createBackendClient({ baseUrl: backendUrl, token: "eval" }),
		audit: false,
		approver: approveAll,
		asker: async () => ({ cancelled: true }),
	});
	requestChars = [];
	const started = Date.now();
	let timedOut = false;
	let error: string | undefined;
	let outcome: string | undefined;
	const timer = setTimeout(() => {
		timedOut = true;
		session.abort();
	}, timeoutSeconds * 1000);
	try {
		outcome = await session.prompt(question.q);
	} catch (caught) {
		error = caught instanceof Error ? caught.message : String(caught);
	} finally {
		clearTimeout(timer);
		await session.close();
	}
	const messages = session.messages as unknown as Array<Record<string, any>>;
	const assistants = messages.filter(m => m.role === "assistant");
	if (!error && assistants.length !== requestChars.length) error = `${assistants.length} replies for ${requestChars.length} requests`;
	for (const [i, m] of assistants.entries()) {
		// A request that failed (Ollama queue timeout, our own abort) returns no usage at all: that is a failed
		// request, not a truncated prompt. Every call that did answer must carry a prompt count.
		if (m.stopReason === "error" || m.stopReason === "aborted") {
			error ??= `model request failed (${m.stopReason}): ${m.errorMessage ?? "no message"}`;
			continue;
		}
		const problem = truncationProblem(m.usage.input + m.usage.cacheRead, m.usage.output, requestChars[i] ?? 0);
		if (problem && !error) error = `truncation guard: ${problem}`;
	}
	const finalText = [...assistants]
		.reverse()
		.find(m => m.content.some((part: { type: string }) => part.type === "text"))
		?.content.filter((part: { type: string }) => part.type === "text")
		.map((part: { text: string }) => part.text)
		.join("");
	return {
		id: question.id,
		q: question.q,
		model: modelRef,
		outcome,
		timed_out: timedOut,
		error,
		latency_ms: Date.now() - started,
		final_text: finalText ?? "",
		model_calls: assistants.map(m => ({
			prompt_tokens: m.usage.input + m.usage.cacheRead,
			request_chars: requestChars[assistants.indexOf(m)],
			completion_tokens: m.usage.output,
			stop_reason: m.stopReason,
			duration_ms: m.duration,
			ttft_ms: m.ttft,
		})),
		tool_calls: assistants.flatMap(m =>
			m.content.filter((part: { type: string }) => part.type === "toolCall").map((part: { name: string; arguments: unknown }) => ({ name: part.name, arguments: part.arguments })),
		),
		messages,
	};
}

mkdirSync(join(outPath, ".."), { recursive: true });
writeFileSync(`${outPath}.config.json`, JSON.stringify({ model: modelRef, baseUrl, backendUrl, temperature: 0, timeoutSeconds, maxTokens: model.maxTokens, numCtx, systemPrompt: DEFAULT_SYSTEM_PROMPT }, null, 2));
let next = 0;
const total = todo.length;
await Promise.all(
	Array.from({ length: workers }, async () => {
		while (next < total) {
			const question = todo[next++]!;
			const record = await runOne(question);
			appendFileSync(outPath, `${JSON.stringify(record)}\n`);
			const calls = (record.tool_calls as unknown[]).length;
			console.error(`${question.id} ${(Number(record.latency_ms) / 1000).toFixed(0)}s tools=${calls} ${record.error ?? record.outcome}`);
		}
	}),
);
