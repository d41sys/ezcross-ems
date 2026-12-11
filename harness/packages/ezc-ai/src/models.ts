/**
 * Built-in model catalog and lookups.
 *
 * Design adapted from oh-my-pi (omp) packages/ai registry + packages/catalog — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Model figures
 * (ids, limits, USD per 1M tokens) match omp's catalog data at commit 2e5311b.
 */

import type { Api, Model, Provider, Usage } from "./types.ts";

const ANTHROPIC_BASE_URL = "https://api.anthropic.com";
const OPENAI_BASE_URL = "https://api.openai.com/v1";

function anthropic(
	id: string,
	name: string,
	price: [input: number, output: number, cacheRead: number, cacheWrite: number],
	contextWindow: number,
	maxTokens: number,
): Model<"anthropic-messages"> {
	const [input, output, cacheRead, cacheWrite] = price;
	return {
		id,
		name,
		api: "anthropic-messages",
		provider: "anthropic",
		baseUrl: ANTHROPIC_BASE_URL,
		reasoning: true,
		input: ["text", "image"],
		cost: { input, output, cacheRead, cacheWrite },
		contextWindow,
		maxTokens,
	};
}

function openai(
	id: string,
	name: string,
	reasoning: boolean,
	price: [input: number, output: number, cacheRead: number],
	contextWindow: number,
	maxTokens: number,
): Model<"openai-chat"> {
	const [input, output, cacheRead] = price;
	return {
		id,
		name,
		api: "openai-chat",
		provider: "openai",
		baseUrl: OPENAI_BASE_URL,
		reasoning,
		input: ["text", "image"],
		cost: { input, output, cacheRead, cacheWrite: 0 },
		contextWindow,
		maxTokens,
	};
}

const CATALOG: Record<Provider, readonly Model[]> = {
	anthropic: [
		// 200k: the adapter never sends the `context-1m-2025-08-07` beta (omp does not either),
		// so the 1M window and its long-context pricing tier are not reachable.
		anthropic("claude-sonnet-4-5", "Claude Sonnet 4.5", [3, 15, 0.3, 3.75], 200_000, 64_000),
		anthropic("claude-opus-4-1", "Claude Opus 4.1", [15, 75, 1.5, 18.75], 200_000, 32_000),
		anthropic("claude-haiku-4-5", "Claude Haiku 4.5", [1, 5, 0.1, 1.25], 200_000, 64_000),
	],
	// Served through Chat Completions (`openai-chat`). omp routes every openai/* id to the Responses API;
	// these five are the ids OpenAI's model pages document as supporting `v1/chat/completions`.
	// Responses-only ids (codex, *-pro, deep-research) are deliberately absent.
	openai: [
		openai("gpt-4.1", "GPT-4.1", false, [2, 8, 0.5], 1_047_576, 32_768),
		openai("gpt-4.1-mini", "GPT-4.1 mini", false, [0.4, 1.6, 0.1], 1_047_576, 32_768),
		openai("gpt-4o-mini", "GPT-4o mini", false, [0.15, 0.6, 0.075], 128_000, 16_384),
		openai("gpt-5", "GPT-5", true, [1.25, 10, 0.125], 400_000, 128_000),
		openai("gpt-5-mini", "GPT-5 Mini", true, [0.25, 2, 0.025], 400_000, 128_000),
	],
	// Discovered from the running server (`discoverLocalModels`), never listed statically.
	local: [],
};

function cloneModel<TApi extends Api = Api>(entry: Model<TApi>): Model<TApi> {
	return {
		...entry,
		input: [...entry.input],
		cost: { ...entry.cost },
	};
}

export function getProviders(): Provider[] {
	return Object.keys(CATALOG);
}

export function getModels(provider: Provider): Model[] {
	if (!Object.hasOwn(CATALOG, provider)) return [];
	return CATALOG[provider]!.map((entry) => cloneModel(entry));
}

export function getModel<TApi extends Api = Api>(provider: Provider, modelId: string): Model<TApi> | undefined {
	if (!Object.hasOwn(CATALOG, provider)) return undefined;
	const found = CATALOG[provider]!.find((entry) => entry.id === modelId);
	return found ? (cloneModel(found) as Model<TApi>) : undefined;
}

/** Fill `usage.cost` from the model's USD-per-million-token prices; returns it. */
export function calculateCost(model: Model, usage: Usage): Usage["cost"] {
	const perToken = (pricePerMillion: number, tokens: number) => (pricePerMillion * tokens) / 1_000_000;
	const cost = usage.cost;
	cost.input = perToken(model.cost.input, usage.input);
	cost.output = perToken(model.cost.output, usage.output);
	cost.cacheRead = perToken(model.cost.cacheRead, usage.cacheRead);
	cost.cacheWrite = perToken(model.cost.cacheWrite, usage.cacheWrite);
	cost.total = cost.input + cost.output + cost.cacheRead + cost.cacheWrite;
	return cost;
}
