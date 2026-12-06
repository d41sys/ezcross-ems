/**
 * API-key credential store: explicit key → env → macOS Keychain → auth.json.
 *
 * Design adapted from oh-my-pi (omp) packages/ai auth-storage.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. API keys only:
 * no subscription OAuth flows are implemented (see `OAuthProvider`).
 */

import { randomBytes } from "node:crypto";
import { chmodSync, lstatSync, mkdirSync, readFileSync, renameSync, type Stats, unlinkSync, writeFileSync } from "node:fs";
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

const FORBIDDEN_PROVIDER_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function isValidProviderKey(provider: string): boolean {
	return typeof provider === "string" && provider.trim() !== "" && !FORBIDDEN_PROVIDER_KEYS.has(provider);
}

function lstatOrNull(path: string): Stats | undefined {
	try {
		return lstatSync(path);
	} catch (error) {
		if ((error as NodeJS.ErrnoException).code === "ENOENT") return undefined;
		throw error;
	}
}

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
		const trimmedExplicit = typeof explicitKey === "string" ? explicitKey.trim() : "";
		if (trimmedExplicit) return { key: trimmedExplicit, source: "option" };
		if (!isValidProviderKey(provider)) return undefined;
		const fromEnv = getEnvApiKey(provider, this.#env);
		if (fromEnv) return { key: fromEnv, source: "env" };
		const fromKeychain = await this.#readKeychain(provider);
		if (fromKeychain) return { key: fromKeychain, source: "keychain" };
		const fileData = this.#readFile();
		const fromFile = fileData && Object.hasOwn(fileData, provider) ? fileData[provider]?.key : undefined;
		return fromFile ? { key: fromFile, source: "file" } : undefined;
	}

	/** Persist a key: Keychain on macOS, otherwise `auth.json` (mode 0600, atomic write). */
	async setApiKey(provider: Provider, key: string): Promise<ApiKeySource> {
		if (!isValidProviderKey(provider)) {
			throw new Error(`Invalid provider name "${provider}".`);
		}
		const trimmedKey = typeof key === "string" ? key.trim() : "";
		if (!trimmedKey) {
			throw new Error(`API key for "${provider}" must not be empty.`);
		}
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
				trimmedKey,
			]);
			if (result.exitCode !== 0) {
				throw new Error(`Keychain write failed for ${provider}: ${result.stderr.trim() || `exit ${result.exitCode}`}`);
			}
			return "keychain";
		}
		const existing = lstatOrNull(this.authPath);
		if (existing?.isSymbolicLink()) {
			throw new Error(`Refusing to write ${this.authPath}: symlinks are not allowed.`);
		}
		if (existing && !existing.isFile()) {
			throw new Error(`Refusing to write ${this.authPath}: target is not a regular file.`);
		}
		if (existing && (existing.mode & 0o077) !== 0) {
			throw new Error(`Refusing to write ${this.authPath}: group/other can access it; run chmod 600 first.`);
		}
		const data = this.#readFile() ?? (Object.create(null) as AuthFile);
		data[provider] = { type: "api_key", key: trimmedKey };
		this.#writeFileAtomic(data);
		return "file";
	}

	/** Remove a stored key from Keychain (macOS) and/or auth.json. Returns the layers cleared. */
	async deleteApiKey(provider: Provider): Promise<ApiKeySource[]> {
		if (!isValidProviderKey(provider)) return [];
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
		if (data && Object.hasOwn(data, provider)) {
			delete data[provider];
			if (Object.keys(data).length === 0) {
				const existing = lstatOrNull(this.authPath);
				if (existing?.isFile()) unlinkSync(this.authPath);
			} else {
				this.#writeFileAtomic(data);
			}
			cleared.push("file");
		}
		return cleared;
	}

	#writeFileAtomic(data: AuthFile): void {
		const dir = dirname(this.authPath);
		mkdirSync(dir, { recursive: true, mode: 0o700 });
		chmodSync(dir, 0o700);
		const tmpPath = join(dir, `.auth.json.${process.pid}.${randomBytes(6).toString("hex")}.tmp`);
		try {
			writeFileSync(tmpPath, `${JSON.stringify(data, null, 2)}\n`, { mode: 0o600, flag: "wx" });
			chmodSync(tmpPath, 0o600);
			renameSync(tmpPath, this.authPath);
		} catch (error) {
			try {
				unlinkSync(tmpPath);
			} catch {}
			throw error;
		}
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
		const stat = lstatOrNull(this.authPath);
		if (!stat) return undefined;
		if (stat.isSymbolicLink() || !stat.isFile()) {
			this.#warn(`Ignoring ${this.authPath}: refusing to read non-regular file or symlink.`);
			return undefined;
		}
		const mode = stat.mode & 0o777;
		if ((mode & 0o077) !== 0) {
			this.#warn(
				`Ignoring ${this.authPath}: permissions ${mode.toString(8)} allow group/other access; run chmod 600.`,
			);
			return undefined;
		}
		let parsed: unknown;
		try {
			parsed = JSON.parse(readFileSync(this.authPath, "utf8"));
		} catch (error) {
			this.#warn(`Ignoring ${this.authPath}: ${(error as Error).message}`);
			return undefined;
		}
		if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
			this.#warn(`Ignoring ${this.authPath}: expected a JSON object at top level.`);
			return undefined;
		}
		const clean = Object.create(null) as AuthFile;
		for (const [key, value] of Object.entries(parsed)) {
			if (!isValidProviderKey(key)) continue;
			if (value === null || typeof value !== "object" || Array.isArray(value)) continue;
			const entry = value as { type?: unknown; key?: unknown };
			if (entry.type !== "api_key" || typeof entry.key !== "string") continue;
			const trimmed = entry.key.trim();
			if (!trimmed) continue;
			clean[key] = { type: "api_key", key: trimmed };
		}
		return clean;
	}
}
