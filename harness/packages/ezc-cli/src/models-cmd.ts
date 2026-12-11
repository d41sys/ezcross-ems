/**
 * `ezc models [provider]` — list catalog models and key availability.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli/models-cli — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim. Flat catalog
 * table (no box-drawing / refresh / find actions in v1).
 */

import {
	AuthStorage,
	discoverLocalModels,
	type FetchLike,
	getModel,
	getModels,
	getProviders,
	isKeylessProvider,
	LOCAL_BASE_URL_ENV,
	LOCAL_PROVIDER,
	LocalServerError,
	type Model,
	type Provider,
	resolveLocalBaseUrl,
} from "@ezcross/ezc-ai";
import { parseModelRef } from "./args.ts";
import { redactSensitiveText, stripControlAndAnsi, validateHttpBaseUrl } from "./backend-auth.ts";
import type { Io } from "./io.ts";

const KEY_INVALID_CHARS_RE = /[^\x21-\x7e]/;

export interface ModelsCommandOptions {
	provider?: string;
	auth: AuthStorage;
	io: Io;
	/** Environment for `EZC_LOCAL_BASE_URL` (default process.env). */
	env?: Record<string, string | undefined>;
	fetch?: FetchLike;
}

/** Where `local` models come from: injected env/fetch so tests and `--backend`-style overrides stay hermetic. */
export interface LocalDiscoveryDeps {
	env?: Record<string, string | undefined>;
	fetch?: FetchLike;
}

function formatPrice(value: unknown): string {
	return typeof value === "number" && Number.isFinite(value) && value >= 0 ? `$${value}/M` : "n/a";
}

function formatLimit(value: unknown): string {
	return typeof value === "number" && Number.isFinite(value) && value > 0 ? String(value) : "n/a";
}

function formatCost(model: Model): string {
	const cost = (model as { cost?: { input?: unknown; output?: unknown } }).cost;
	return `in ${formatPrice(cost?.input)} out ${formatPrice(cost?.output)}`;
}

function pad(text: string, width: number): string {
	return text.length >= width ? text : text + " ".repeat(width - text.length);
}

function padLeft(text: string, width: number): string {
	return text.length >= width ? text : " ".repeat(width - text.length) + text;
}

/** Render one provider's models as a plain-text table. */
export async function renderModelsTable(
	models: readonly Model[],
	auth: AuthStorage,
): Promise<string[]> {
	const rows: Array<{ id: string; context: string; maxTokens: string; cost: string; key: string }> = [];
	const keyStatusCache = new Map<string, string>();

	for (const model of models) {
		if (!model || typeof model !== "object") continue;
		const provider = typeof model.provider === "string" ? model.provider : "";
		let keyStatus = keyStatusCache.get(provider);
		if (keyStatus === undefined) {
			if (!provider) {
				keyStatus = "missing";
			} else if (isKeylessProvider(provider)) {
				keyStatus = "not needed";
			} else {
				try {
					const resolved = await auth.resolveApiKey(provider);
					keyStatus = resolved && typeof resolved.source === "string" ? stripControlAndAnsi(resolved.source) : "missing";
				} catch {
					keyStatus = "error";
				}
			}
			keyStatusCache.set(provider, keyStatus);
		}
		const cleanId = typeof model.id === "string" ? stripControlAndAnsi(model.id).trim() : "";
		rows.push({
			id: cleanId || "(unknown)",
			context: formatLimit(model.contextWindow),
			maxTokens: formatLimit(model.maxTokens),
			cost: formatCost(model),
			key: keyStatus,
		});
	}

	let wId = 2;
	let wCtx = 7;
	let wMax = 9;
	let wCost = 4;
	let wKey = 3;
	for (const row of rows) {
		if (row.id.length > wId) wId = row.id.length;
		if (row.context.length > wCtx) wCtx = row.context.length;
		if (row.maxTokens.length > wMax) wMax = row.maxTokens.length;
		if (row.cost.length > wCost) wCost = row.cost.length;
		if (row.key.length > wKey) wKey = row.key.length;
	}
	const header =
		`${pad("id", wId)}  ${padLeft("context", wCtx)}  ${padLeft("maxTokens", wMax)}  ${pad("cost", wCost)}  ${pad("key", wKey)}`;
	const lines = [header, "-".repeat(header.length)];
	for (const row of rows) {
		lines.push(
			`${pad(row.id, wId)}  ${padLeft(row.context, wCtx)}  ${padLeft(row.maxTokens, wMax)}  ${pad(row.cost, wCost)}  key: ${row.key}`,
		);
	}
	return lines;
}

export async function runModelsCommand(options: ModelsCommandOptions): Promise<number> {
	const knownProviders = getProviders();
	if (options.provider !== undefined && !knownProviders.includes(options.provider)) {
		const safeProvider = stripControlAndAnsi(String(options.provider));
		options.io.stderr(`Unknown provider "${safeProvider}". Known: ${knownProviders.join(", ")}\n`);
		return 1;
	}

	const providers: Provider[] = options.provider !== undefined ? [options.provider] : knownProviders;

	if (providers.length === 0) {
		options.io.stdout("(no providers registered)\n");
		return 0;
	}

	for (const provider of providers) {
		if (provider === LOCAL_PROVIDER) {
			const code = await renderLocalModels(options, options.provider !== undefined);
			if (code !== 0) return code;
			continue;
		}
		const models = getModels(provider);
		options.io.stdout(`\n${provider} (${models.length})\n`);
		if (models.length === 0) {
			options.io.stdout("  (no models)\n");
			continue;
		}
		const lines = await renderModelsTable(models, options.auth);
		for (const line of lines) options.io.stdout(`${line}\n`);
	}
	return 0;
}

/**
 * List the models the local server offers. Listing every provider only prints a
 * hint (no network call); `ezc models local` queries the server and fails clearly when it is down.
 */
async function renderLocalModels(options: ModelsCommandOptions, explicit: boolean): Promise<number> {
	const rawBaseUrl = resolveLocalBaseUrl(options.env ?? process.env);
	let baseUrl: string;
	try {
		baseUrl = validateHttpBaseUrl(rawBaseUrl, LOCAL_BASE_URL_ENV);
	} catch (error) {
		if (!explicit) {
			options.io.stdout(`\n${LOCAL_PROVIDER} (invalid ${LOCAL_BASE_URL_ENV})\n  Set ${LOCAL_BASE_URL_ENV} to an http(s) URL without embedded credentials.\n`);
			return 0;
		}
		options.io.stderr(`${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`);
		return 1;
	}

	if (!explicit) {
		options.io.stdout(`\n${LOCAL_PROVIDER} (server at ${baseUrl})\n  Run: ezc models local\n`);
		return 0;
	}
	try {
		const models = await discoverLocalModels({ baseUrl, fetch: options.fetch });
		options.io.stdout(`\n${LOCAL_PROVIDER} (${models.length}) at ${baseUrl}\n`);
		if (models.length === 0) {
			options.io.stdout(`  The server is up but serves no models (Ollama: ollama pull <name>).\n`);
			return 0;
		}
		for (const line of await renderModelsTable(models, options.auth)) options.io.stdout(`${line}\n`);
		return 0;
	} catch (error) {
		options.io.stderr(`${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`);
		return 1;
	}
}

async function resolveLocalModel(
	id: string,
	io: Io,
	deps: LocalDiscoveryDeps,
): Promise<{ model: Model; apiKey: string } | { exitCode: number }> {
	const rawBaseUrl = resolveLocalBaseUrl(deps.env ?? process.env);
	let baseUrl: string;
	try {
		baseUrl = validateHttpBaseUrl(rawBaseUrl, LOCAL_BASE_URL_ENV);
	} catch (error) {
		io.stderr(`${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`);
		return { exitCode: 1 };
	}

	try {
		const models = await discoverLocalModels({ baseUrl, fetch: deps.fetch });
		const model = models.find(entry => entry.id === id);
		if (model) return { model, apiKey: "" };
		const available = models.map(entry => stripControlAndAnsi(entry.id)).filter(Boolean);
		io.stderr(
			`The local server at ${baseUrl} does not serve "${stripControlAndAnsi(id)}". ` +
				`${available.length > 0 ? `Available: ${available.join(", ")}` : "It serves no models."} ` +
				`(${LOCAL_BASE_URL_ENV} selects the server)\n`,
		);
	} catch (error) {
		const msg = error instanceof LocalServerError ? error.message : error instanceof Error ? error.message : String(error);
		io.stderr(`${redactSensitiveText(msg)}\n`);
	}
	return { exitCode: 1 };
}

/** Resolve `provider/id` and ensure a key is available; exit code 2 when missing. */
export async function resolveModelOrExit(
	ref: string,
	auth: AuthStorage,
	io: Io,
	deps: LocalDiscoveryDeps = {},
): Promise<{ model: Model; apiKey: string } | { exitCode: number }> {
	let provider: string;
	let id: string;
	try {
		({ provider, id } = parseModelRef(ref));
	} catch (error) {
		io.stderr(`${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`);
		return { exitCode: 1 };
	}

	if (provider === LOCAL_PROVIDER) return resolveLocalModel(id, io, deps);
	const knownProviders = getProviders();
	const model = knownProviders.includes(provider) ? getModel(provider, id) : undefined;
	if (!model) {
		const safeProvider = stripControlAndAnsi(provider);
		const safeId = stripControlAndAnsi(id);
		io.stderr(`Unknown model ${safeProvider}/${safeId}. Run: ezc models ${safeProvider}\n`);
		return { exitCode: 1 };
	}
	let resolved: Awaited<ReturnType<AuthStorage["resolveApiKey"]>>;
	try {
		resolved = await auth.resolveApiKey(provider);
	} catch (error) {
		const msg = error instanceof Error ? error.message : String(error);
		io.stderr(`Failed to resolve API key for ${provider}: ${redactSensitiveText(msg)}\n`);
		return { exitCode: 2 };
	}
	if (!resolved) {
		io.stderr(`No API key for ${provider}. Run: ezc login ${provider}\n`);
		return { exitCode: 2 };
	}
	const key = typeof resolved.key === "string" ? resolved.key.trim() : "";
	if (!key || KEY_INVALID_CHARS_RE.test(key)) {
		io.stderr(
			`Invalid API key for ${provider} (must contain only printable ASCII; no whitespace or control characters). Run: ezc login ${provider}\n`,
		);
		return { exitCode: 2 };
	}
	return { model, apiKey: key };
}
