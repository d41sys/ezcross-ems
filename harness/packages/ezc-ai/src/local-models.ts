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

/** Validate and normalize an HTTP(S) base URL for a local OpenAI-compatible server. */
function parseHttpBaseUrl(raw: string): string {
	let parsed: URL;
	try {
		parsed = new URL(raw);
	} catch {
		throw new LocalServerError(
			raw,
			`Invalid local model server URL "${raw}": expected an http:// or https:// URL (${LOCAL_BASE_URL_ENV}).`,
		);
	}
	if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
		throw new LocalServerError(
			raw,
			`Unsupported protocol "${parsed.protocol}" for local model server URL "${raw}": only http: and https: are allowed.`,
		);
	}
	const cleaned = raw.replace(/^[\u0000-\u0020]+|[\u0000-\u0020]+$/g, "").replace(/[\t\r\n]/g, "");
	const authority = cleaned.slice(parsed.protocol.length).replace(/^[/\\]+/, "").split(/[/\\?#]/, 1)[0] ?? "";
	if (parsed.username || parsed.password || authority.includes("@")) {
		throw new LocalServerError(
			raw,
			`Local model server URL "${raw}" must not contain embedded credentials.`,
		);
	}
	if (parsed.search || parsed.hash || raw.includes("?") || raw.includes("#")) {
		throw new LocalServerError(
			raw,
			`Local model server URL "${raw}" must not contain a query string or fragment.`,
		);
	}
	return `${parsed.origin}${parsed.pathname}`.replace(/\/+$/, "");
}

/**
 * Base URL from `EZC_LOCAL_BASE_URL`, trailing slashes dropped and `/v1` appended when missing
 * (`http://host:11434` and `http://host:11434/v1` both work, as in omp's Ollama setup).
 */
export function resolveLocalBaseUrl(env: Record<string, string | undefined> = process.env): string {
	const raw = env[LOCAL_BASE_URL_ENV]?.trim();
	if (!raw) return DEFAULT_LOCAL_BASE_URL;
	const trimmed = parseHttpBaseUrl(raw);
	return trimmed.endsWith("/v1") ? trimmed : `${trimmed}/v1`;
}

/** Model entry for `local/<id>`; limits are conservative because the server does not state them. */
export function createLocalModel(
	id: string,
	baseUrl: string = DEFAULT_LOCAL_BASE_URL,
	limits: { contextWindow?: number; maxTokens?: number } = {},
): Model<"openai-chat"> {
	const contextWindow = positiveNumber(limits.contextWindow) ?? FALLBACK_CONTEXT_WINDOW;
	const requestedMaxTokens = positiveNumber(limits.maxTokens) ?? FALLBACK_MAX_TOKENS;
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
		maxTokens: Math.min(requestedMaxTokens, contextWindow),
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
	const baseUrl = options.baseUrl !== undefined ? parseHttpBaseUrl(options.baseUrl.trim()) : resolveLocalBaseUrl();
	const timeoutMs = options.timeoutMs ?? DISCOVERY_TIMEOUT_MS;
	if (!Number.isFinite(timeoutMs) || timeoutMs < 0) {
		throw new LocalServerError(baseUrl, `Invalid discovery timeout ${String(timeoutMs)} ms: expected a non-negative finite number.`);
	}
	if (options.signal?.aborted) {
		throw options.signal.reason ?? new Error("Local model discovery was aborted");
	}
	const timeout = AbortSignal.timeout(timeoutMs);
	const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
	const send = options.fetch ?? ((input, init) => fetch(input, init));
	let response: Response;
	try {
		response = await send(`${baseUrl}/models`, { method: "GET", headers: { accept: "application/json" }, signal });
	} catch (error) {
		if (options.signal?.aborted) throw error;
		const cause = timeout.aborted ? new Error(`no answer within ${timeoutMs} ms`) : error;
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
	let rawPayload: unknown;
	try {
		rawPayload = await response.json();
	} catch (error) {
		if (options.signal?.aborted) throw error;
		if (timeout.aborted) {
			throw new LocalServerError(baseUrl, unreachableMessage(baseUrl, new Error(`no answer within ${timeoutMs} ms`)));
		}
		rawPayload = undefined;
	}
	const data =
		rawPayload !== null && typeof rawPayload === "object" && !Array.isArray(rawPayload)
			? (rawPayload as { data?: unknown }).data
			: undefined;
	if (!Array.isArray(data)) {
		throw new LocalServerError(
			baseUrl,
			`Local model server at ${baseUrl} did not return an OpenAI-style model list (expected {"data": [...]}).`,
		);
	}
	const models: Model<"openai-chat">[] = [];
	for (const entry of data) {
		if (entry === null || typeof entry !== "object" || Array.isArray(entry)) continue;
		const record = entry as Record<string, unknown>;
		if (typeof record.id !== "string" || record.id.trim() === "") continue;
		models.push(
			createLocalModel(record.id, baseUrl, {
				// vLLM reports `max_model_len`; LM Studio and some proxies `context_length`.
				contextWindow: positiveNumber(record.max_model_len) ?? positiveNumber(record.context_length),
			}),
		);
	}
	return models.sort((a, b) => a.id.localeCompare(b.id));
}
