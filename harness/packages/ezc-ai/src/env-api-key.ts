/**
 * Provider → environment variable lookup for API keys.
 *
 * Design adapted from oh-my-pi (omp) packages/ai env-api-key.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import type { Provider } from "./types.ts";

const ENV_VAR_BY_PROVIDER: Record<Provider, string> = {
	anthropic: "ANTHROPIC_API_KEY",
	openai: "OPENAI_API_KEY",
};

/** Providers that talk to a self-hosted server and need no credential. */
const KEYLESS_PROVIDERS: Record<Provider, true> = { local: true };

export function isKeylessProvider(provider: Provider): boolean {
	return Object.hasOwn(KEYLESS_PROVIDERS, provider) && KEYLESS_PROVIDERS[provider] === true;
}

export function getEnvApiKeyName(provider: Provider): string | undefined {
	return Object.hasOwn(ENV_VAR_BY_PROVIDER, provider) ? ENV_VAR_BY_PROVIDER[provider] : undefined;
}

/** Key from the provider's env var; empty or whitespace-only strings count as unset. */
export function getEnvApiKey(
	provider: Provider,
	vars: Record<string, string | undefined> = process.env,
): string | undefined {
	const name = getEnvApiKeyName(provider);
	const value = name === undefined ? undefined : vars[name];
	const trimmed = typeof value === "string" ? value.trim() : "";
	return trimmed ? trimmed : undefined;
}

export function listProvidersWithEnvKey(): Provider[] {
	return Object.keys(ENV_VAR_BY_PROVIDER);
}
