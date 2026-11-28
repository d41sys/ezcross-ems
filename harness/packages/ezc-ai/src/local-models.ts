/**
 * `local` provider: a self-hosted OpenAI-compatible server (Ollama, vLLM, LM Studio).
 *
 * Design adapted from oh-my-pi (omp) packages/catalog provider-models/openai-compat.ts
 * and packages/coding-agent config/model-discovery.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Like omp, local
 * models are discovered from the running server instead of listed statically;
 * `/v1/models` is used because every engine above serves it.
 */

import type { FetchLike, Model } from "./types.ts";

export const LOCAL_PROVIDER = "local";
export const LOCAL_BASE_URL_ENV = "EZC_LOCAL_BASE_URL";
/** Ollama's OpenAI-compatible endpoint. */
export const DEFAULT_LOCAL_BASE_URL = "http://localhost:11434/v1";

/** `/models` does not report limits for most engines; omp falls back to these figures. */
const FALLBACK_CONTEXT_WINDOW = 128_000;
const FALLBACK_MAX_TOKENS = 8192;
const DISCOVERY_TIMEOUT_MS = 3000;

/** The local server cannot be reached or did not answer like an OpenAI-compatible `/models` endpoint. */
export class LocalServerError extends Error {
	readonly baseUrl: string;
	constructor(baseUrl: string, message: string) {
		super(message);
		this.name = "LocalServerError";
		this.baseUrl = baseUrl;
	}
}

/**
 * Base URL from `EZC_LOCAL_BASE_URL`, trailing slashes dropped and `/v1` appended when missing
 * (`http://host:11434` and `http://host:11434/v1` both work, as in omp's Ollama setup).
 */
export function resolveLocalBaseUrl(env: Record<string, string | undefined> = process.env): string {
	const raw = env[LOCAL_BASE_URL_ENV]?.trim();
	if (!raw) return DEFAULT_LOCAL_BASE_URL;
	const trimmed = raw.replace(/\/+$/, "");
	return trimmed.endsWith("/v1") ? trimmed : `${trimmed}/v1`;
}

/** Model entry for `local/<id>`; limits are conservative because the server does not state them. */
export function createLocalModel(
	id: string,
	baseUrl: string = DEFAULT_LOCAL_BASE_URL,
	limits: { contextWindow?: number; maxTokens?: number } = {},
): Model<"openai-chat"> {
	const contextWindow = limits.contextWindow ?? FALLBACK_CONTEXT_WINDOW;
	return {
		id,
		name: id,
		api: "openai-chat",
		provider: LOCAL_PROVIDER,
		baseUrl,
		reasoning: false,
		input: ["text"],
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow,
		maxTokens: Math.min(limits.maxTokens ?? FALLBACK_MAX_TOKENS, contextWindow),
	};
}

export interface DiscoverLocalModelsOptions {
	/** Defaults to `resolveLocalBaseUrl()`. */
	baseUrl?: string;
	fetch?: FetchLike;
	signal?: AbortSignal;
	timeoutMs?: number;
}

function positiveNumber(value: unknown): number | undefined {
	return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : undefined;
}

function unreachableMessage(baseUrl: string, cause: unknown): string {
	const reason = cause instanceof Error ? cause.message : String(cause);
	return (
		`Cannot reach the local model server at ${baseUrl} (${reason}). ` +
		`Start it (for Ollama: "ollama serve") or point ${LOCAL_BASE_URL_ENV} at a running OpenAI-compatible server.`
	);
}

/**
 * List the models the local server offers (`GET <baseUrl>/models`), sorted by id.
 * @throws LocalServerError when the server is unreachable, slow, or not OpenAI-compatible.
 */
export async function discoverLocalModels(options: DiscoverLocalModelsOptions = {}): Promise<Model<"openai-chat">[]> {
	const baseUrl = options.baseUrl ?? resolveLocalBaseUrl();
	const timeout = AbortSignal.timeout(options.timeoutMs ?? DISCOVERY_TIMEOUT_MS);
	const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
	const send = options.fetch ?? ((input, init) => fetch(input, init));
	let response: Response;
	try {
		response = await send(`${baseUrl}/models`, { method: "GET", headers: { accept: "application/json" }, signal });
	} catch (error) {
		if (options.signal?.aborted) throw error;
		const cause = timeout.aborted ? new Error(`no answer within ${options.timeoutMs ?? DISCOVERY_TIMEOUT_MS} ms`) : error;
		throw new LocalServerError(baseUrl, unreachableMessage(baseUrl, cause));
	}
	if (!response.ok) {
		await response.body?.cancel().catch(() => undefined);
		throw new LocalServerError(
			baseUrl,
			`Local model server at ${baseUrl} answered ${response.status} ${response.statusText} on GET /models; ` +
				`is ${LOCAL_BASE_URL_ENV} pointing at an OpenAI-compatible endpoint?`,
		);
	}
	let payload: { data?: Array<Record<string, unknown>> };
	try {
		payload = (await response.json()) as typeof payload;
	} catch {
		payload = {};
	}
	if (!Array.isArray(payload.data)) {
		throw new LocalServerError(
			baseUrl,
			`Local model server at ${baseUrl} did not return an OpenAI-style model list (expected {"data": [...]}).`,
		);
	}
	const models: Model<"openai-chat">[] = [];
	for (const entry of payload.data) {
		if (typeof entry?.id !== "string" || entry.id === "") continue;
		models.push(
			createLocalModel(entry.id, baseUrl, {
				// vLLM reports `max_model_len`; LM Studio and some proxies `context_length`.
				contextWindow: positiveNumber(entry.max_model_len) ?? positiveNumber(entry.context_length),
			}),
		);
	}
	return models.sort((a, b) => a.id.localeCompare(b.id));
}
