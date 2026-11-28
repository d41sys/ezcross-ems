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
	return KEYLESS_PROVIDERS[provider] === true;
}

export function getEnvApiKeyName(provider: Provider): string | undefined {
	return ENV_VAR_BY_PROVIDER[provider];
}

/** Key from the provider's env var; empty strings count as unset. */
export function getEnvApiKey(
	provider: Provider,
	vars: Record<string, string | undefined> = process.env,
): string | undefined {
	const name = ENV_VAR_BY_PROVIDER[provider];
	const value = name === undefined ? undefined : vars[name];
	return value ? value : undefined;
}

export function listProvidersWithEnvKey(): Provider[] {
	return Object.keys(ENV_VAR_BY_PROVIDER);
}
