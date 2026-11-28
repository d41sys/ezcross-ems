import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { AuthStorage, type CommandRunner, getEnvApiKey, getEnvApiKeyName, KEYCHAIN_SERVICE } from "../src/index.ts";

let home: string;
let warnings: string[];

beforeEach(() => {
	home = mkdtempSync(join(tmpdir(), "ezc-auth-"));
	warnings = [];
});

afterEach(() => {
	rmSync(home, { recursive: true, force: true });
});

/** Fake `security` CLI backed by an in-memory map; records every argv. */
function fakeKeychain(initial: Record<string, string> = {}) {
	const items = new Map(Object.entries(initial));
	const calls: string[][] = [];
	const run: CommandRunner = async (argv) => {
		calls.push(argv);
		const account = argv[argv.indexOf("-a") + 1]!;
		if (argv[1] === "find-generic-password") {
			const key = items.get(account);
			return key
				? { exitCode: 0, stdout: `${key}\n`, stderr: "" }
				: { exitCode: 44, stdout: "", stderr: "The specified item could not be found in the keychain." };
		}
		items.set(account, argv[argv.indexOf("-w") + 1]!);
		return { exitCode: 0, stdout: "", stderr: "" };
	};
	return { run, calls, items };
}

function writeAuthFile(data: unknown, mode: number) {
	mkdirSync(join(home, ".ezcross-agent"), { recursive: true });
	const path = join(home, ".ezcross-agent", "auth.json");
	writeFileSync(path, JSON.stringify(data));
	chmodSync(path, mode);
	return path;
}

function storage(platform: NodeJS.Platform, env: Record<string, string> = {}, run?: CommandRunner) {
	return new AuthStorage({ home, env, platform, runCommand: run, warn: (m) => warnings.push(m) });
}

describe("env-api-key", () => {
	it("maps anthropic to ANTHROPIC_API_KEY and ignores empty values", () => {
		expect(getEnvApiKeyName("anthropic")).toBe("ANTHROPIC_API_KEY");
		expect(getEnvApiKey("anthropic", { ANTHROPIC_API_KEY: "sk-env" })).toBe("sk-env");
		expect(getEnvApiKey("anthropic", { ANTHROPIC_API_KEY: "" })).toBeUndefined();
		expect(getEnvApiKey("unknown-provider", { ANTHROPIC_API_KEY: "x" })).toBeUndefined();
	});
});

describe("AuthStorage lookup order", () => {
	it("prefers the explicit key, then env, then Keychain, then auth.json", async () => {
		writeAuthFile({ anthropic: { type: "api_key", key: "sk-file" } }, 0o600);
		const keychain = fakeKeychain({ anthropic: "sk-keychain" });

		const all = storage("darwin", { ANTHROPIC_API_KEY: "sk-env" }, keychain.run);
		expect(await all.resolveApiKey("anthropic", "sk-option")).toEqual({ key: "sk-option", source: "option" });
		expect(await all.resolveApiKey("anthropic")).toEqual({ key: "sk-env", source: "env" });
		expect(keychain.calls).toHaveLength(0);

		const noEnv = storage("darwin", {}, keychain.run);
		expect(await noEnv.resolveApiKey("anthropic")).toEqual({ key: "sk-keychain", source: "keychain" });
		expect(keychain.calls[0]).toEqual([
			"security",
			"find-generic-password",
			"-s",
			KEYCHAIN_SERVICE,
			"-a",
			"anthropic",
			"-w",
		]);

		const emptyKeychain = storage("darwin", {}, fakeKeychain().run);
		expect(await emptyKeychain.resolveApiKey("anthropic")).toEqual({ key: "sk-file", source: "file" });
	});

	it("skips the Keychain off macOS", async () => {
		const keychain = fakeKeychain({ anthropic: "sk-keychain" });
		expect(await storage("linux", {}, keychain.run).getApiKey("anthropic")).toBeUndefined();
		expect(keychain.calls).toHaveLength(0);
	});

	it("falls through when the security CLI cannot be spawned", async () => {
		writeAuthFile({ anthropic: { type: "api_key", key: "sk-file" } }, 0o600);
		const broken: CommandRunner = async () => {
			throw new Error("ENOENT");
		};
		expect(await storage("darwin", {}, broken).getApiKey("anthropic")).toBe("sk-file");
	});

	it("refuses auth.json readable by group/other, with a warning", async () => {
		writeAuthFile({ anthropic: { type: "api_key", key: "sk-file" } }, 0o644);
		expect(await storage("linux").getApiKey("anthropic")).toBeUndefined();
		expect(warnings[0]).toContain("chmod 600");
	});

	it("warns on malformed auth.json", async () => {
		const path = writeAuthFile({}, 0o600);
		writeFileSync(path, "{not json");
		expect(await storage("linux").getApiKey("anthropic")).toBeUndefined();
		expect(warnings).toHaveLength(1);
	});
});

describe("AuthStorage.setApiKey", () => {
	it("writes the macOS Keychain with -U", async () => {
		const keychain = fakeKeychain();
		const store = storage("darwin", {}, keychain.run);
		expect(await store.setApiKey("anthropic", "sk-new")).toBe("keychain");
		expect(keychain.calls[0]).toEqual([
			"security",
			"add-generic-password",
			"-U",
			"-s",
			KEYCHAIN_SERVICE,
			"-a",
			"anthropic",
			"-w",
			"sk-new",
		]);
		expect(await store.getApiKey("anthropic")).toBe("sk-new");
	});

	it("surfaces a Keychain write failure", async () => {
		const failing: CommandRunner = async () => ({ exitCode: 1, stdout: "", stderr: "User interaction is not allowed." });
		await expect(storage("darwin", {}, failing).setApiKey("anthropic", "k")).rejects.toThrow(
			"User interaction is not allowed.",
		);
	});

	it("writes auth.json with mode 0600 elsewhere, keeping other providers", async () => {
		writeAuthFile({ other: { type: "api_key", key: "sk-other" } }, 0o600);
		const store = storage("linux");
		expect(await store.setApiKey("anthropic", "sk-new")).toBe("file");
		expect(statSync(store.authPath).mode & 0o777).toBe(0o600);
		expect(JSON.parse(readFileSync(store.authPath, "utf8"))).toEqual({
			other: { type: "api_key", key: "sk-other" },
			anthropic: { type: "api_key", key: "sk-new" },
		});
		expect(await store.getApiKey("anthropic")).toBe("sk-new");
	});

	it("creates the directory on first write", async () => {
		const store = storage("linux");
		await store.setApiKey("anthropic", "sk-first");
		expect(statSync(store.authPath).mode & 0o777).toBe(0o600);
	});

	it("refuses to overwrite a world-readable auth.json", async () => {
		writeAuthFile({ other: { type: "api_key", key: "sk-other" } }, 0o644);
		await expect(storage("linux").setApiKey("anthropic", "k")).rejects.toThrow("chmod 600");
	});
});
