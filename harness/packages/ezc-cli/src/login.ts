/**
 * `ezc login` / `ezc logout` — store or clear provider API keys.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli/login-cli — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim. API-key only
 * (no OAuth / browser flow).
 */

import {
	AuthStorage,
	getProviders,
	isKeylessProvider,
	KEYCHAIN_SERVICE,
	LOCAL_BASE_URL_ENV,
	type Provider,
} from "@ezcross/ezc-ai";
import { redactSensitiveText, stripControlAndAnsi } from "./backend-auth.ts";
import type { Io } from "./io.ts";

const KEY_INVALID_CHARS_RE = /[^\x21-\x7e]/;

export interface LoginCommandOptions {
	provider: string;
	apiKey?: string;
	auth: AuthStorage;
	io: Io;
}

/** @throws Error with a user-facing message when `provider` cannot hold a stored key. */
function assertKnownProvider(provider: string): Provider {
	const known = getProviders();
	if (typeof provider !== "string" || !known.includes(provider)) {
		const safeProvider = stripControlAndAnsi(String(provider));
		throw new Error(`Unknown provider "${safeProvider}". Known: ${known.join(", ") || "(none)"}`);
	}
	if (isKeylessProvider(provider)) {
		throw new Error(`Provider "${provider}" needs no API key; set ${LOCAL_BASE_URL_ENV} to choose the server.`);
	}
	return provider;
}

function describeStore(source: string, auth: AuthStorage): string {
	if (source === "keychain") return `macOS Keychain (service ${KEYCHAIN_SERVICE})`;
	if (source === "file") return stripControlAndAnsi(auth.authPath);
	return stripControlAndAnsi(source);
}

/** Store an API key for `provider`; prompts hidden when `--api-key` is omitted. */
export async function runLoginCommand(options: LoginCommandOptions): Promise<number> {
	let provider: Provider;
	try {
		provider = assertKnownProvider(options.provider);
	} catch (error) {
		options.io.stderr(`Login failed: ${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`);
		return 1;
	}
	let rawKey: string;
	if (options.apiKey !== undefined) {
		rawKey = options.apiKey;
	} else {
		try {
			rawKey = await options.io.readHidden(`API key for ${provider}: `);
		} catch (error) {
			options.io.stderr(
				`Login failed: ${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`,
			);
			return 1;
		}
	}
	const key = rawKey.trim();
	if (!key) {
		options.io.stderr("Login failed: empty API key\n");
		return 1;
	}
	if (KEY_INVALID_CHARS_RE.test(key)) {
		options.io.stderr(
			"Login failed: API key must contain only printable ASCII (no whitespace or control characters)\n",
		);
		return 1;
	}
	try {
		const source = await options.auth.setApiKey(provider, key);
		options.io.stdout(`Logged in to ${provider}\n`);
		options.io.stdout(`Credentials saved to ${describeStore(source, options.auth)}\n`);
		return 0;
	} catch (error) {
		const rawMsg = error instanceof Error ? error.message : String(error);
		options.io.stderr(`Login failed: ${redactSensitiveText(rawMsg, [key])}\n`);
		return 1;
	}
}

export interface LogoutCommandOptions {
	provider: string;
	auth: AuthStorage;
	io: Io;
}

/** Remove a stored API key for `provider`. */
export async function runLogoutCommand(options: LogoutCommandOptions): Promise<number> {
	let provider: Provider;
	try {
		provider = assertKnownProvider(options.provider);
	} catch (error) {
		options.io.stderr(
			`Logout failed: ${redactSensitiveText(error instanceof Error ? error.message : String(error))}\n`,
		);
		return 1;
	}
	try {
		const cleared = await options.auth.deleteApiKey(provider);
		if (cleared.length === 0) {
			options.io.stdout(`No stored credentials for ${provider}\n`);
			return 0;
		}
		options.io.stdout(`Logged out of ${provider} (${cleared.join(", ")})\n`);
		return 0;
	} catch (error) {
		const rawMsg = error instanceof Error ? error.message : String(error);
		options.io.stderr(`Logout failed: ${redactSensitiveText(rawMsg)}\n`);
		return 1;
	}
}
