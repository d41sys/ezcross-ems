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
import type { Io } from "./io.ts";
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

function formatCost(model: Model): string {
	return `in $${model.cost.input}/M out $${model.cost.output}/M`;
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
	for (const model of models) {
		const resolved = isKeylessProvider(model.provider) ? undefined : await auth.resolveApiKey(model.provider);
		rows.push({
			id: model.id,
			context: String(model.contextWindow),
			maxTokens: String(model.maxTokens),
			cost: formatCost(model),
			key: isKeylessProvider(model.provider) ? "not needed" : resolved ? resolved.source : "missing",
		});
	}
	const wId = Math.max(2, ...rows.map(r => r.id.length), "id".length);
	const wCtx = Math.max(7, ...rows.map(r => r.context.length), "context".length);
	const wMax = Math.max(9, ...rows.map(r => r.maxTokens.length), "maxTokens".length);
	const wCost = Math.max(4, ...rows.map(r => r.cost.length), "cost".length);
	const wKey = Math.max(3, ...rows.map(r => r.key.length), "key".length);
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
	const providers: Provider[] = options.provider
		? [options.provider]
		: getProviders();

	if (options.provider && !getProviders().includes(options.provider)) {
		options.io.stderr(`Unknown provider "${options.provider}". Known: ${getProviders().join(", ")}\n`);
		return 1;
	}

	if (providers.length === 0) {
		options.io.stdout("(no providers registered)\n");
		return 0;
	}

	for (const provider of providers) {
		if (provider === LOCAL_PROVIDER) {
			const code = await renderLocalModels(options, Boolean(options.provider));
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
	const baseUrl = resolveLocalBaseUrl(options.env ?? process.env);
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
		options.io.stderr(`${error instanceof Error ? error.message : String(error)}\n`);
		return 1;
	}
}

async function resolveLocalModel(
	id: string,
	io: Io,
	deps: LocalDiscoveryDeps,
): Promise<{ model: Model; apiKey: string } | { exitCode: number }> {
	const baseUrl = resolveLocalBaseUrl(deps.env ?? process.env);
	try {
		const models = await discoverLocalModels({ baseUrl, fetch: deps.fetch });
		const model = models.find(entry => entry.id === id);
		if (model) return { model, apiKey: "" };
		io.stderr(
			`The local server at ${baseUrl} does not serve "${id}". ` +
				`${models.length > 0 ? `Available: ${models.map(entry => entry.id).join(", ")}` : "It serves no models."} ` +
				`(${LOCAL_BASE_URL_ENV} selects the server)\n`,
		);
	} catch (error) {
		io.stderr(`${error instanceof LocalServerError ? error.message : String(error)}\n`);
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
		io.stderr(`${error instanceof Error ? error.message : String(error)}\n`);
		return { exitCode: 1 };
	}

	if (provider === LOCAL_PROVIDER) return resolveLocalModel(id, io, deps);
	const model = getModel(provider, id);
	if (!model) {
		io.stderr(`Unknown model ${provider}/${id}. Run: ezc models ${provider}\n`);
		return { exitCode: 1 };
	}
	const resolved = await auth.resolveApiKey(provider);
	if (!resolved) {
		io.stderr(`No API key for ${provider}. Run: ezc login ${provider}\n`);
		return { exitCode: 2 };
	}
	return { model, apiKey: resolved.key };
}
