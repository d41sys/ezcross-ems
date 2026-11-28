/**
 * API-key credential store: explicit key → env → macOS Keychain → auth.json.
 *
 * Design adapted from oh-my-pi (omp) packages/ai auth-storage.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. API keys only:
 * no subscription OAuth flows are implemented (see `OAuthProvider`).
 */

import { chmodSync, existsSync, mkdirSync, readFileSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { getEnvApiKey } from "./env-api-key.ts";
import type { Provider } from "./types.ts";

export const KEYCHAIN_SERVICE = "ezcross-agent";

export interface CommandResult {
	exitCode: number;
	stdout: string;
	stderr: string;
}

/** Runs an argv command; injectable so tests never touch the real Keychain. */
export type CommandRunner = (argv: string[]) => Promise<CommandResult>;

export type ApiKeySource = "option" | "env" | "keychain" | "file";

export interface ResolvedApiKey {
	key: string;
	source: ApiKeySource;
}

export interface AuthStorageOptions {
	/** Home directory holding `.ezcross-agent/auth.json`; defaults to `os.homedir()`. */
	home?: string;
	env?: Record<string, string | undefined>;
	platform?: NodeJS.Platform;
	runCommand?: CommandRunner;
	warn?: (message: string) => void;
}

/** OAuth credential shape kept for interface parity with omp; nothing implements it here. */
export interface OAuthCredentials {
	access: string;
	refresh: string;
	expires: number;
	[key: string]: unknown;
}

export interface OAuthLoginCallbacks {
	onAuth(info: { url: string; instructions?: string }): void;
	onPrompt(prompt: { message: string; placeholder?: string }): Promise<string>;
	onProgress?(message: string): void;
	signal?: AbortSignal;
}

/**
 * Interface for a future first-party OAuth login. Deliberately unimplemented:
 * the harness authenticates with API keys only.
 */
export interface OAuthProvider {
	readonly id: Provider;
	readonly name: string;
	login(callbacks: OAuthLoginCallbacks): Promise<OAuthCredentials>;
	refreshToken?(credentials: OAuthCredentials, signal?: AbortSignal): Promise<OAuthCredentials>;
	getApiKey?(credentials: OAuthCredentials): string;
}

interface AuthFileEntry {
	type: "api_key";
	key: string;
}

type AuthFile = Record<Provider, AuthFileEntry>;

export const bunCommandRunner: CommandRunner = async (argv) => {
	const proc = Bun.spawn(argv, { stdout: "pipe", stderr: "pipe", stdin: "ignore" });
	const [stdout, stderr, exitCode] = await Promise.all([
		new Response(proc.stdout).text(),
		new Response(proc.stderr).text(),
		proc.exited,
	]);
	return { exitCode, stdout, stderr };
};

export class AuthStorage {
	readonly authPath: string;
	readonly #env: Record<string, string | undefined>;
	readonly #platform: NodeJS.Platform;
	readonly #run: CommandRunner;
	readonly #warn: (message: string) => void;

	constructor(options: AuthStorageOptions = {}) {
		this.authPath = join(options.home ?? homedir(), ".ezcross-agent", "auth.json");
		this.#env = options.env ?? process.env;
		this.#platform = options.platform ?? process.platform;
		this.#run = options.runCommand ?? bunCommandRunner;
		this.#warn = options.warn ?? ((message) => console.warn(message));
	}

	async getApiKey(provider: Provider, explicitKey?: string): Promise<string | undefined> {
		return (await this.resolveApiKey(provider, explicitKey))?.key;
	}

	/** Like `getApiKey`, also reporting which layer supplied the key. */
	async resolveApiKey(provider: Provider, explicitKey?: string): Promise<ResolvedApiKey | undefined> {
		if (explicitKey) return { key: explicitKey, source: "option" };
		const fromEnv = getEnvApiKey(provider, this.#env);
		if (fromEnv) return { key: fromEnv, source: "env" };
		const fromKeychain = await this.#readKeychain(provider);
		if (fromKeychain) return { key: fromKeychain, source: "keychain" };
		const fromFile = this.#readFile()?.[provider]?.key;
		return fromFile ? { key: fromFile, source: "file" } : undefined;
	}

	/** Persist a key: Keychain on macOS, otherwise `auth.json` (mode 0600). */
	async setApiKey(provider: Provider, key: string): Promise<ApiKeySource> {
		if (this.#platform === "darwin") {
			const result = await this.#run([
				"security",
				"add-generic-password",
				"-U",
				"-s",
				KEYCHAIN_SERVICE,
				"-a",
				provider,
				"-w",
				key,
			]);
			if (result.exitCode !== 0) {
				throw new Error(`Keychain write failed for ${provider}: ${result.stderr.trim() || `exit ${result.exitCode}`}`);
			}
			return "keychain";
		}
		if (existsSync(this.authPath) && (statSync(this.authPath).mode & 0o077) !== 0) {
			throw new Error(`Refusing to write ${this.authPath}: group/other can access it; run chmod 600 first.`);
		}
		const data = this.#readFile() ?? {};
		data[provider] = { type: "api_key", key };
		mkdirSync(dirname(this.authPath), { recursive: true, mode: 0o700 });
		writeFileSync(this.authPath, `${JSON.stringify(data, null, 2)}\n`, { mode: 0o600 });
		chmodSync(this.authPath, 0o600);
		return "file";
	}

	/** Remove a stored key from Keychain (macOS) and/or auth.json. Returns the layers cleared. */
	async deleteApiKey(provider: Provider): Promise<ApiKeySource[]> {
		const cleared: ApiKeySource[] = [];
		if (this.#platform === "darwin") {
			const result = await this.#run([
				"security",
				"delete-generic-password",
				"-s",
				KEYCHAIN_SERVICE,
				"-a",
				provider,
			]);
			if (result.exitCode === 0) cleared.push("keychain");
		}
		const data = this.#readFile();
		if (data?.[provider]) {
			delete data[provider];
			if (Object.keys(data).length === 0) {
				if (existsSync(this.authPath)) unlinkSync(this.authPath);
			} else {
				writeFileSync(this.authPath, `${JSON.stringify(data, null, 2)}\n`, { mode: 0o600 });
				chmodSync(this.authPath, 0o600);
			}
			cleared.push("file");
		}
		return cleared;
	}


	async #readKeychain(provider: Provider): Promise<string | undefined> {
		if (this.#platform !== "darwin") return undefined;
		try {
			const result = await this.#run([
				"security",
				"find-generic-password",
				"-s",
				KEYCHAIN_SERVICE,
				"-a",
				provider,
				"-w",
			]);
			const key = result.stdout.trim();
			return result.exitCode === 0 && key ? key : undefined;
		} catch {
			// `security` missing or not spawnable: fall through to the file layer.
			return undefined;
		}
	}

	#readFile(): AuthFile | undefined {
		if (!existsSync(this.authPath)) return undefined;
		const mode = statSync(this.authPath).mode & 0o777;
		if ((mode & 0o077) !== 0) {
			this.#warn(
				`Ignoring ${this.authPath}: permissions ${mode.toString(8)} allow group/other access; run chmod 600.`,
			);
			return undefined;
		}
		try {
			return JSON.parse(readFileSync(this.authPath, "utf8")) as AuthFile;
		} catch (error) {
			this.#warn(`Ignoring ${this.authPath}: ${(error as Error).message}`);
			return undefined;
		}
	}
}
