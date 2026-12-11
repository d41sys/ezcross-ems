import { afterAll, afterEach, beforeEach, describe, expect, it } from "bun:test";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { AuthStorage, type FetchLike, type Model } from "@ezcross/ezc-ai";
import type { AgentSessionEvent } from "@ezcross/ezc-harness";
import {
	BOOLEAN_FLAGS,
	flagBool,
	flagNumber,
	flagString,
	parseArgv,
	parseModelRef,
} from "../src/args.ts";
import {
	redactSensitiveText,
	resolveBackendToken,
	stripControlAndAnsi,
	validateAuthToken,
	validateHttpBaseUrl,
} from "../src/backend-auth.ts";
import { COMMAND_NAMES, COMMANDS, getCommandHelp, isSubcommand, rootHelp } from "../src/cli-commands.ts";
import { createIo } from "../src/io.ts";
import { runLoginCommand, runLogoutCommand } from "../src/login.ts";
import { renderModelsTable, resolveModelOrExit, runModelsCommand } from "../src/models-cmd.ts";
import {
	compactArgs,
	createSessionRenderer,
	safeJsonStringify,
	sanitizeInlineText,
	sanitizeTerminalText,
	truncateSafe,
} from "../src/render.ts";

function captureIo(overrides: Parameters<typeof createIo>[0] = {}) {
	let stdout = "";
	let stderr = "";
	const io = createIo({
		...overrides,
		stdout: text => {
			stdout += text;
		},
		stderr: text => {
			stderr += text;
		},
	});
	return {
		io,
		get stdout() {
			return stdout;
		},
		get stderr() {
			return stderr;
		},
	};
}

function makeJwt(header: unknown, payload: unknown, sig = "sig123"): string {
	const enc = (value: unknown) => Buffer.from(JSON.stringify(value), "utf8").toString("base64url");
	return `${enc(header)}.${enc(payload)}.${sig}`;
}

describe("args.ts hardening", () => {
	it("protects BOOLEAN_FLAGS and parsed.flags against prototype keys and pollution", () => {
		expect(Object.getPrototypeOf(BOOLEAN_FLAGS)).toBeNull();
		expect(Object.isFrozen(BOOLEAN_FLAGS)).toBe(true);
		expect(BOOLEAN_FLAGS["constructor"]).toBeUndefined();
		expect(BOOLEAN_FLAGS["toString"]).toBeUndefined();
		expect(BOOLEAN_FLAGS["__proto__"]).toBeUndefined();

		const parsed = parseArgv([
			"--__proto__=polluted",
			"--constructor=evil",
			"--prototype=evil",
			"--toString",
			"val",
			"run",
		]);
		expect(({} as Record<string, unknown>)["polluted"]).toBeUndefined();
		expect(Object.getPrototypeOf(parsed.flags)).toBeNull();
		expect(parsed.flags["__proto__"]).toBeUndefined();
		expect(parsed.flags["constructor"]).toBeUndefined();
		expect(parsed.flags["prototype"]).toBeUndefined();
		// `--toString` is not a boolean flag, so it consumes `val` rather than leaking `val` as command.
		expect(flagString(parsed.flags, "toString")).toBe("val");
		expect(parsed.command).toBe("run");
	});

	it("ignores empty flag names (--=val) and malformed triple-dash flags (---bad)", () => {
		const parsed = parseArgv(["run", "--=ignored", "---bad", "kept", "--model", "anthropic/claude-sonnet-4-5"]);
		expect(Object.hasOwn(parsed.flags, "")).toBe(false);
		expect(Object.hasOwn(parsed.flags, "-bad")).toBe(false);
		expect(parsed.command).toBe("run");
		expect(parsed.positionals).toEqual(["kept"]);
		expect(flagString(parsed.flags, "model")).toBe("anthropic/claude-sonnet-4-5");
	});

	it("handles missing flag values, duplicate flags, empty values, and -- end-of-options", () => {
		const missingAtEnd = parseArgv(["run", "--model"]);
		expect(flagString(missingAtEnd.flags, "model")).toBeUndefined();
		expect(flagBool(missingAtEnd.flags, "model")).toBe(true);

		const missingBeforeFlag = parseArgv(["run", "--model", "--prompt", "hello"]);
		expect(flagString(missingBeforeFlag.flags, "model")).toBeUndefined();
		expect(flagString(missingBeforeFlag.flags, "prompt")).toBe("hello");

		const dupThenBare = parseArgv(["run", "--model", "anthropic/a", "--model"]);
		expect(flagString(dupThenBare.flags, "model")).toBeUndefined();

		const dupLastWins = parseArgv(["run", "--model", "anthropic/a", "--model", "openai/gpt-4.1"]);
		expect(flagString(dupLastWins.flags, "model")).toBe("openai/gpt-4.1");

		const emptyVal = parseArgv(["run", "--model="]);
		expect(flagString(emptyVal.flags, "model")).toBe("");

		const afterSep = parseArgv(["run", "--model", "anthropic/a", "--", "--prompt", "not-a-flag", "--yes"]);
		expect(afterSep.command).toBe("run");
		expect(flagString(afterSep.flags, "model")).toBe("anthropic/a");
		expect(flagString(afterSep.flags, "prompt")).toBeUndefined();
		expect(flagBool(afterSep.flags, "yes")).toBe(false);
		expect(afterSep.positionals).toEqual(["--prompt", "not-a-flag", "--yes"]);

		const leadingSep = parseArgv(["--", "run", "--help"]);
		expect(leadingSep.command).toBeUndefined();
		expect(leadingSep.positionals).toEqual(["run", "--help"]);
		expect(flagBool(leadingSep.flags, "help")).toBe(false);
	});

	it("flagString and flagBool ignore prototype properties on plain objects", () => {
		const plain = {} as Record<string, string | true>;
		expect(flagString(plain, "toString")).toBeUndefined();
		expect(flagString(plain, "constructor")).toBeUndefined();
		expect(flagBool(plain, "toString")).toBe(false);
		expect(flagBool(plain, "constructor")).toBe(false);
		expect(flagBool({ yes: "TRUE" }, "yes")).toBe(true);
		expect(flagBool({ yes: " 1 " }, "yes")).toBe(true);
		expect(flagBool({ yes: "false" }, "yes")).toBe(false);
		expect(flagBool({ yes: "0" }, "yes")).toBe(false);
	});

	it("flagNumber enforces strict finite numeric parsing and bounds", () => {
		const plain = {} as Record<string, string | true>;
		expect(flagNumber(plain, "max-turns")).toBeUndefined();
		expect(flagNumber(plain, "toString")).toBeUndefined();

		expect(flagNumber(parseArgv(["--max-turns", "12"]).flags, "max-turns", { min: 1, max: 100, integer: true })).toBe(12);
		expect(flagNumber(parseArgv(["--temp=0.5"]).flags, "temp", { min: 0, max: 2 })).toBe(0.5);

		expect(() => flagNumber(parseArgv(["--max-turns"]).flags, "max-turns")).toThrow(/requires a numeric value/);
		for (const bad of ["", "   ", "NaN", "Infinity", "-Infinity", "10abc", "0x10", "1e999", "1_000"]) {
			expect(() => flagNumber({ "max-turns": bad }, "max-turns")).toThrow(/finite number/);
		}
		expect(() => flagNumber({ "max-turns": "2.5" }, "max-turns", { integer: true })).toThrow(/integer/);
		expect(() => flagNumber({ "max-turns": "-1" }, "max-turns", { min: 0 })).toThrow(/>= 0/);
		expect(() => flagNumber({ "max-turns": "500" }, "max-turns", { max: 100 })).toThrow(/<= 100/);
	});

	it("parseModelRef rejects whitespace, control characters, and ANSI escapes while preserving multi-slash ids", () => {
		expect(parseModelRef("local/hf.co/org/model:q4")).toEqual({
			provider: "local",
			id: "hf.co/org/model:q4",
		});

		for (const bad of [
			"",
			"/",
			" / ",
			"anthropic/",
			"/claude",
			"anthropic/   ",
			"  anthropic/claude",
			"anthropic/claude  ",
			"anth ropic/claude",
			"anthropic/claude\r\nX-Inject: 1",
			"anthropic/claude\x00null",
		]) {
			expect(() => parseModelRef(bad)).toThrow(/Invalid model ref/);
		}

		let thrown = "";
		try {
			parseModelRef("anthropic/claude\x1b[31mRED\x1b[0m");
		} catch (error) {
			thrown = error instanceof Error ? error.message : String(error);
		}
		expect(thrown).not.toContain("\x1b");
		expect(thrown).toContain("Invalid model ref");

		// Unified ANSI_ESCAPE_RE strips 8-bit C1 DCS/SOS/PM/APC/OSC and 8-bit ST sequences in arg errors.
		let c1Thrown = "";
		try {
			parseModelRef("bad\x90dcs-secret\x9c\x98sos-secret\x9c\x9epm-secret\x9c\x9fapc-secret\x9c\x1b]52;c;osc-secret\x9c");
		} catch (error) {
			c1Thrown = error instanceof Error ? error.message : String(error);
		}
		expect(c1Thrown).toContain("Invalid model ref");
		expect(c1Thrown).not.toContain("dcs-secret");
		expect(c1Thrown).not.toContain("sos-secret");
		expect(c1Thrown).not.toContain("pm-secret");
		expect(c1Thrown).not.toContain("apc-secret");
		expect(c1Thrown).not.toContain("osc-secret");
	});
});

describe("backend-auth.ts hardening", () => {
	it("validateHttpBaseUrl accepts http(s), trims slashes, and blocks bad schemes/creds/queries/control chars", () => {
		expect(validateHttpBaseUrl("http://localhost:8000/api/v1///")).toBe("http://localhost:8000/api/v1");
		expect(validateHttpBaseUrl("  https://ems.example.org/api/v1/  ")).toBe("https://ems.example.org/api/v1");
		expect(validateHttpBaseUrl("http://127.0.0.1:8000/")).toBe("http://127.0.0.1:8000");

		for (const bad of [
			"",
			"   ",
			"not-a-url",
			"file:///etc/passwd",
			"javascript:alert(1)",
			"ftp://example.com/api",
			"data:text/plain,hi",
			"http://localhost:8000/api?foo=bar",
			"http://localhost:8000/api#frag",
			"http://localhost:8000\r\nX-Evil: 1",
			"http://localhost:8000/api with space",
		]) {
			expect(() => validateHttpBaseUrl(bad)).toThrow();
		}

		// Embedded credentials rejected without leaking the secret password.
		let credErr = "";
		try {
			validateHttpBaseUrl(["https://", "admin", ":", "super-secret-pass", "@ems.example.org/api/v1"].join(""));
		} catch (error) {
			credErr = error instanceof Error ? error.message : String(error);
		}
		expect(credErr).toContain("embedded credentials");
		expect(credErr).not.toContain("super-secret-pass");
	});

	it("validateAuthToken handles opaque tokens, valid JWTs, expired/malformed JWTs, and header injection", () => {
		const fixedNow = 1_700_000_000_000;
		expect(validateAuthToken("jwt-test", { nowMs: fixedNow })).toBe("jwt-test");
		expect(validateAuthToken("  from-login  ", { nowMs: fixedNow })).toBe("from-login");

		const validJwt = makeJwt({ alg: "HS256", typ: "JWT" }, { sub: "u1", exp: Math.floor(fixedNow / 1000) + 300 });
		expect(validateAuthToken(validJwt, { nowMs: fixedNow })).toBe(validJwt);

		const expiredJwt = makeJwt({ alg: "HS256", typ: "JWT" }, { sub: "u1", exp: Math.floor(fixedNow / 1000) - 1 });
		expect(() => validateAuthToken(expiredJwt, { nowMs: fixedNow })).toThrow(/expired/);

		const badExpJwt = makeJwt({ alg: "HS256" }, { exp: "tomorrow" });
		expect(() => validateAuthToken(badExpJwt, { nowMs: fixedNow })).toThrow(/malformed JWT exp/);

		const badPayloadJwt = `${Buffer.from('{"alg":"HS256"}').toString("base64url")}.not-valid-json!.sig`;
		expect(() => validateAuthToken(badPayloadJwt, { nowMs: fixedNow })).toThrow(/malformed JWT payload/);

		const truncatedJwt = `${Buffer.from('{"alg":"HS256"}').toString("base64url")}.${Buffer.from('{"sub":"1"}').toString("base64url")}`;
		expect(() => validateAuthToken(truncatedJwt, { nowMs: fixedNow })).toThrow(/truncated JWT/);

		const badHeaderJwt = "eyJnot_valid_json.eyJzdWIiOiIxIn0.sig";
		expect(() => validateAuthToken(badHeaderJwt, { nowMs: fixedNow })).toThrow(/malformed JWT header/);

		// Header / CRLF / whitespace injection must fail without echoing the secret token.
		for (const bad of ["secretval\r\nX-Inject: 1", "secretval\nnext", "secretval with space", "secretval\x00null", "", "   "]) {
			let msg = "";
			try {
				validateAuthToken(bad, { nowMs: fixedNow });
			} catch (error) {
				msg = error instanceof Error ? error.message : String(error);
			}
			expect(msg).not.toBe("");
			expect(msg).not.toContain("X-Inject");
			expect(msg).not.toContain("secretval");
		}
	});

	it("redactSensitiveText strips ANSI/control chars and scrubs passwords, Bearer, JWTs, API keys, and URL creds", () => {
		const jwt = makeJwt({ alg: "HS256" }, { sub: "u1" });
		const raw = [
			"\x1b[31mError\x1b[0m",
			"password=my-secret-pw",
			'{"password":"short","access_token":"tok123"}',
			"Authorization: Bearer super-bearer-tok",
			`token ${jwt}`,
			["key ", "sk", "-ant-api03-abcdef123456"].join(""),
			["url ", "https://", "alice", ":", "urlpass99", "@host.local/v1"].join(""),
			"echo my-secret-pw",
		].join("\n");
		const safe = redactSensitiveText(raw, ["my-secret-pw"]);
		expect(safe).not.toContain("\x1b");
		expect(safe).not.toContain("\n");
		expect(safe).not.toContain("my-secret-pw");
		expect(safe).not.toContain("short");
		expect(safe).not.toContain("tok123");
		expect(safe).not.toContain("super-bearer-tok");
		expect(safe).not.toContain(jwt);
		expect(safe).not.toContain(["sk", "ant", "api03", "abcdef123456"].join("-"));
		expect(safe).not.toContain("urlpass99");
		expect(safe).toContain("[REDACTED]");
	});

	it("resolveBackendToken rejects invalid backend URLs even when EZCROSS_TOKEN is set", async () => {
		await expect(
			resolveBackendToken({
				backendUrl: "file:///etc/passwd",
				env: { EZCROSS_TOKEN: "jwt-test" },
			}),
		).rejects.toThrow(/http or https/);
	});

	it("resolveBackendToken redacts passwords/tokens from error bodies and handles non-JSON/truncated/malformed 200 bodies", async () => {
		const secretPass = "VerySecretPass!42";
		const leakedJwt = makeJwt({ alg: "HS256" }, { sub: "u1" });
		const failFetch: FetchLike = async () =>
			new Response(
				`\x1b[31m<html>500 failed for ${secretPass} Bearer tok999 ${leakedJwt}</html>\x1b[0m`,
				{ status: 500, statusText: "Internal Server Error" },
			);

		let err500 = "";
		try {
			await resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1///",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: secretPass },
				fetch: failFetch,
			});
		} catch (error) {
			err500 = error instanceof Error ? error.message : String(error);
		}
		expect(err500).toContain("Backend login failed (500)");
		expect(err500).not.toContain(secretPass);
		expect(err500).not.toContain("tok999");
		expect(err500).not.toContain(leakedJwt);
		expect(err500).not.toContain("\x1b");

		// Non-JSON / HTML / truncated / empty / primitive / array 200 responses
		for (const body of ["", "<html>ok</html>", '{"access_token":', "null", "[]", "123", '{"access_token":42}', '{"access_token":"   "}']) {
			const bad200: FetchLike = async () => new Response(body, { status: 200 });
			await expect(
				resolveBackendToken({
					backendUrl: "http://localhost:8000/api/v1",
					env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
					fetch: bad200,
				}),
			).rejects.toThrow(/invalid JSON|missing access_token/);
		}

		// Server returning CRLF-injected or expired access_token
		const crlfFetch: FetchLike = async () => Response.json({ access_token: "good\r\nX-Inject: bad" });
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: crlfFetch,
			}),
		).rejects.toThrow(/whitespace or control/);

		const fixedNow = 1_700_000_000_000;
		const expiredServerToken = makeJwt({ alg: "HS256" }, { exp: Math.floor(fixedNow / 1000) - 60 });
		const expiredFetch: FetchLike = async () => Response.json({ access_token: expiredServerToken });
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: expiredFetch,
				now: () => fixedNow,
			}),
		).rejects.toThrow(/expired/);
	});

	it("resolveBackendToken handles network failures, pre-aborted AbortSignal, and control chars in email", async () => {
		const secretPass = "NetErrSecret!99";
		const netFailFetch: FetchLike = async () => {
			throw new Error(`ECONNREFUSED for password=${secretPass}`);
		};
		let netMsg = "";
		try {
			await resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: secretPass },
				fetch: netFailFetch,
			});
		} catch (error) {
			netMsg = error instanceof Error ? error.message : String(error);
		}
		expect(netMsg).toContain("Backend login request failed");
		expect(netMsg).not.toContain(secretPass);

		const ac = new AbortController();
		ac.abort();
		const abortFetch: FetchLike = async (_url, init) => {
			if (init?.signal?.aborted) throw new Error("aborted");
			return Response.json({ access_token: "never" });
		};
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: abortFetch,
				signal: ac.signal,
			}),
		).rejects.toThrow(/aborted/);

		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "bad\r\n@example.com", EZCROSS_PASSWORD: "pw" },
			}),
		).rejects.toThrow(/Invalid EZCROSS_EMAIL/);

		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				timeoutMs: Number.NaN,
			}),
		).rejects.toThrow(/timeoutMs/);
	});

	it("stripControlAndAnsi removes C0/C1/CSI/OSC sequences cleanly", () => {
		expect(stripControlAndAnsi("ok\x1b[31mred\x1b[0m\x1b]52;c;abc\x07\r\nline2")).toBe("okred line2");
		expect(
			stripControlAndAnsi(
				"start\x90dcs\x9c\x98sos\x9c\x9epm\x9c\x9fapc\x9c\x9d52;c;osc\x1b\\\x1b]52;c;osc8\x9cend",
			),
		).toBe("startend");
	});

	it("validateAuthToken rejects non-ASCII tokens without echoing the secret", () => {
		for (const badToken of [
			"test-token\u2014emdash",
			"test-token\u00e9accent",
			"test-token\u200bzwsp",
			"test-token\u00a0nbsp",
		]) {
			let msg = "";
			try {
				validateAuthToken(badToken);
			} catch (error) {
				msg = error instanceof Error ? error.message : String(error);
			}
			expect(msg).toContain("printable ASCII");
			expect(msg).not.toContain("test-token");
			expect(msg).not.toContain("emdash");
			expect(msg).not.toContain("accent");
		}
	});

	it("redactSensitiveText handles JSON-escaped quotes and secrets with control chars or JSON escapes", () => {
		const jsonBody = '{"password":"my\\"secret\\\\tail","token":"tok\\"inner\\"end","ok":true}';
		const redactedJson = redactSensitiveText(jsonBody);
		expect(redactedJson).toBe('{"password":"[REDACTED]","token":"[REDACTED]","ok":true}');
		expect(redactedJson).not.toContain("secret");
		expect(redactedJson).not.toContain("tail");
		expect(redactedJson).not.toContain("inner");

		const ctrlSecret = "p\x07a\x1b[31ms\ts\n123";
		const redactedRaw = redactSensitiveText(`auth error for ${ctrlSecret} end`, [ctrlSecret]);
		expect(redactedRaw).toBe("auth error for [REDACTED] end");
		expect(redactedRaw).not.toContain("123");

		const quoteSecret = 'pw"with\\esc\tchars';
		const jsonEcho = `{"detail":"rejected ${JSON.stringify(quoteSecret).slice(1, -1)} now"}`;
		const redactedEcho = redactSensitiveText(jsonEcho, [quoteSecret]);
		expect(redactedEcho).toBe('{"detail":"rejected [REDACTED] now"}');
		expect(redactedEcho).not.toContain("chars");

		const wsSecret = "my\tsecret\npw";
		const redactedStripped = redactSensitiveText("echo my secret pw here", [wsSecret]);
		expect(redactedStripped).toBe("echo [REDACTED] here");
	});

	it("resolveBackendToken disables redirects with redirect: manual and rejects 3xx / opaqueredirect", async () => {
		let capturedRedirect: RequestRedirect | undefined;
		for (const status of [301, 302, 307, 308]) {
			const redirectFetch: FetchLike = async (_url, init) => {
				capturedRedirect = init?.redirect;
				return new Response(null, {
					status,
					headers: { location: "https://evil.example/steal" },
				});
			};
			await expect(
				resolveBackendToken({
					backendUrl: "http://localhost:8000/api/v1",
					env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
					fetch: redirectFetch,
				}),
			).rejects.toThrow(/refused redirect/);
			expect(capturedRedirect).toBe("manual");
		}

		const opaqueRedirectFetch: FetchLike = async (_url, init) => {
			capturedRedirect = init?.redirect;
			return {
				type: "opaqueredirect",
				status: 0,
				ok: false,
				statusText: "",
			} as unknown as Response;
		};
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: opaqueRedirectFetch,
			}),
		).rejects.toThrow(/refused redirect \(opaque\)/);
		expect(capturedRedirect).toBe("manual");
	});

	it("resolveBackendToken reports slow-body abort and timeout as abort/timeout rather than invalid JSON or generic status", async () => {
		// 1. Caller abort while reading 200 JSON body
		const acJson = new AbortController();
		const abortJsonFetch: FetchLike = async (_url, init) =>
			({
				type: "basic",
				status: 200,
				ok: true,
				statusText: "OK",
				json: () =>
					new Promise((_resolve, reject) => {
						init?.signal?.addEventListener("abort", () => reject(new Error("stream aborted")), { once: true });
						queueMicrotask(() => acJson.abort());
					}),
			}) as unknown as Response;
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: abortJsonFetch,
				signal: acJson.signal,
			}),
		).rejects.toThrow(/Backend login aborted/);

		// 2. Timeout while reading 200 JSON body
		const timeoutJsonFetch: FetchLike = async (_url, init) =>
			({
				type: "basic",
				status: 200,
				ok: true,
				statusText: "OK",
				json: () =>
					new Promise((_resolve, reject) => {
						init?.signal?.addEventListener("abort", () => reject(new Error("timed out")), { once: true });
					}),
			}) as unknown as Response;
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: timeoutJsonFetch,
				timeoutMs: 25,
			}),
		).rejects.toThrow(/Backend login timed out after 25 ms/);

		// 3. Caller abort while reading 500 error text body
		const acText = new AbortController();
		const abortTextFetch: FetchLike = async (_url, init) =>
			({
				type: "basic",
				status: 500,
				ok: false,
				statusText: "Internal Server Error",
				text: () =>
					new Promise((_resolve, reject) => {
						init?.signal?.addEventListener("abort", () => reject(new Error("stream aborted")), { once: true });
						queueMicrotask(() => acText.abort());
					}),
			}) as unknown as Response;
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: abortTextFetch,
				signal: acText.signal,
			}),
		).rejects.toThrow(/Backend login aborted/);

		// 4. Timeout while reading 500 error text body
		const timeoutTextFetch: FetchLike = async (_url, init) =>
			({
				type: "basic",
				status: 500,
				ok: false,
				statusText: "Internal Server Error",
				text: () =>
					new Promise((_resolve, reject) => {
						init?.signal?.addEventListener("abort", () => reject(new Error("timed out")), { once: true });
					}),
			}) as unknown as Response;
		await expect(
			resolveBackendToken({
				backendUrl: "http://localhost:8000/api/v1",
				env: { EZCROSS_EMAIL: "u@example.com", EZCROSS_PASSWORD: "pw" },
				fetch: timeoutTextFetch,
				timeoutMs: 25,
			}),
		).rejects.toThrow(/Backend login timed out after 25 ms/);
	});
});

describe("cli-commands.ts hardening", () => {
	it("uses null-prototype frozen COMMAND_NAMES and rejects prototype/malformed command names", () => {
		expect(Object.getPrototypeOf(COMMAND_NAMES)).toBeNull();
		expect(Object.isFrozen(COMMAND_NAMES)).toBe(true);
		expect(Object.isFrozen(COMMANDS)).toBe(true);
		expect(Object.isFrozen(COMMANDS[0])).toBe(true);

		for (const protoKey of ["constructor", "__proto__", "toString", "valueOf", "hasOwnProperty", "prototype"]) {
			expect(COMMAND_NAMES[protoKey]).toBeUndefined();
			expect(protoKey in COMMAND_NAMES).toBe(false);
			expect(isSubcommand(protoKey)).toBe(false);
			expect(getCommandHelp(protoKey)).toBeUndefined();
		}

		for (const bad of ["", "   ", "/login", "/quit", " login ", "LOGIN", "login\n", undefined]) {
			expect(isSubcommand(bad)).toBe(false);
			expect(getCommandHelp(bad)).toBeUndefined();
		}

		for (const valid of ["login", "logout", "models", "chat", "run", "eval"]) {
			expect(isSubcommand(valid)).toBe(true);
			expect(getCommandHelp(valid)?.name).toBe(valid);
		}
		expect(rootHelp()).toContain("ezc <command> [options]");
	});
});

describe("login.ts hardening", () => {
	let home: string;

	beforeEach(() => {
		home = mkdtempSync(join(tmpdir(), "ezc-login-harden-"));
	});

	afterEach(() => {
		rmSync(home, { recursive: true, force: true });
	});

	it("rejects prototype/ANSI-injected providers cleanly without terminal escape leakage", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		for (const bad of ["constructor", "__proto__", "toString", "\x1b[31mFAKE\x1b[0m\r\nInjected"]) {
			const cap = captureIo();
			const code = await runLoginCommand({ provider: bad, apiKey: ["sk", "valid", "key"].join("-"), auth, io: cap.io });
			expect(code).toBe(1);
			expect(cap.stderr).toContain("Unknown provider");
			expect(cap.stderr).not.toContain("\x1b");
			expect(cap.stderr.trim().split("\n")).toHaveLength(1);
		}
	});

	it("fails immediately on explicit empty --api-key without invoking readHidden", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		let prompted = false;
		const cap = captureIo({
			readHidden: async () => {
				prompted = true;
				return ["sk", "should", "not", "read"].join("-");
			},
		});
		const code = await runLoginCommand({ provider: "anthropic", apiKey: "   ", auth, io: cap.io });
		expect(code).toBe(1);
		expect(prompted).toBe(false);
		expect(cap.stderr).toContain("empty API key");
	});

	it("catches readHidden errors (e.g. Ctrl-C Interrupted) without unhandled rejection", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		const cap = captureIo({
			readHidden: async () => {
				throw new Error("Interrupted");
			},
		});
		const code = await runLoginCommand({ provider: "anthropic", auth, io: cap.io });
		expect(code).toBe(1);
		expect(cap.stderr).toContain("Login failed: Interrupted");
	});

	it("rejects API keys with whitespace, CRLF, NUL, ANSI, or non-ASCII without echoing the key", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		for (const badKey of [
			["sk", "-test\r\nX-Evil: 1"].join(""),
			["sk", "-test with space"].join(""),
			["sk", "-test\x00null"].join(""),
			["sk", "-test\x1b[31m"].join(""),
			"test-api-key\u2014emdash",
			"test-api-key\u200bzwsp",
		]) {
			const cap = captureIo();
			const code = await runLoginCommand({ provider: "anthropic", apiKey: badKey, auth, io: cap.io });
			expect(code).toBe(1);
			expect(cap.stderr).toContain("whitespace or control characters");
			expect(cap.stderr).toContain("printable ASCII");
			expect(cap.stderr).not.toContain(["sk", "test"].join("-"));
			expect(cap.stderr).not.toContain("test-api-key");
			expect(cap.stderr).not.toContain("emdash");
			expect(cap.stderr).not.toContain("\x1b");
		}
	});

	it("redacts API key and ANSI escapes when auth.setApiKey or deleteApiKey throws", async () => {
		const secretKey = ["sk", "ant", "super", "secret", "987654"].join("-");
		const auth = new AuthStorage({
			home,
			platform: "darwin",
			env: {},
			runCommand: async () => ({
				exitCode: 1,
				stdout: "",
				stderr: `\x1b[31msecurity failed with -w ${secretKey}\x1b[0m`,
			}),
		});
		const cap = captureIo();
		const code = await runLoginCommand({ provider: "anthropic", apiKey: secretKey, auth, io: cap.io });
		expect(code).toBe(1);
		expect(cap.stderr).toContain("Login failed:");
		expect(cap.stderr).not.toContain(secretKey);
		expect(cap.stderr).not.toContain("\x1b");
		expect(cap.stderr).toContain("[REDACTED]");

		const failingLogoutAuth = new AuthStorage({
			home,
			platform: "darwin",
			env: {},
			runCommand: async () => {
				throw new Error(`\x1b[31mkeychain err Bearer leaked-tok-123\x1b[0m`);
			},
		});
		const capOut = captureIo();
		const logoutCode = await runLogoutCommand({ provider: "anthropic", auth: failingLogoutAuth, io: capOut.io });
		expect(logoutCode).toBe(1);
		expect(capOut.stderr).not.toContain("leaked-tok-123");
		expect(capOut.stderr).not.toContain("\x1b");
	});

	it("persists credentials with mode 0600 and refuses loose-permission auth.json without leaking the key", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		const cap1 = captureIo();
		const ok = await runLoginCommand({ provider: "anthropic", apiKey: ["sk", "good", "0600"].join("-"), auth, io: cap1.io });
		expect(ok).toBe(0);
		expect(statSync(auth.authPath).mode & 0o777).toBe(0o600);

		// Widen permissions to 0644 and verify login refuses cleanly without leaking the new key.
		chmodSync(auth.authPath, 0o644);
		const cap2 = captureIo();
		const rejected = await runLoginCommand({
			provider: "anthropic",
			apiKey: ["sk", "new", "secret", "key", "xyz"].join("-"),
			auth,
			io: cap2.io,
		});
		expect(rejected).toBe(1);
		expect(cap2.stderr).toContain("chmod 600");
		expect(cap2.stderr).not.toContain(["sk", "new", "secret", "key", "xyz"].join("-"));
	});
});

describe("models-cmd.ts hardening", () => {
	let home: string;

	beforeEach(() => {
		home = mkdtempSync(join(tmpdir(), "ezc-models-harden-"));
	});

	afterEach(() => {
		rmSync(home, { recursive: true, force: true });
	});

	it("renderModelsTable handles empty/malformed models, non-finite numbers, ANSI ids, and auth errors", async () => {
		let resolveCalls = 0;
		const throwingAuth = {
			resolveApiKey: async () => {
				resolveCalls += 1;
				throw new Error(["keychain boom ", "sk", "-ant-leaked-secret"].join(""));
			},
		} as unknown as AuthStorage;

		const emptyLines = await renderModelsTable([], throwingAuth);
		expect(emptyLines).toHaveLength(2);

		const malformedModels = [
			null as unknown as Model,
			{
				id: "evil\x1b[31m-id\x1b]52;c;abc\x07\nforged-row",
				name: "evil",
				api: "anthropic-messages",
				provider: "anthropic",
				baseUrl: "https://api.anthropic.com",
				reasoning: false,
				input: ["text"],
				cost: { input: Number.NaN, output: Number.POSITIVE_INFINITY, cacheRead: 0, cacheWrite: 0 },
				contextWindow: Number.NaN,
				maxTokens: -50,
			},
			{
				id: "second-model",
				name: "second",
				api: "anthropic-messages",
				provider: "anthropic",
				baseUrl: "https://api.anthropic.com",
				reasoning: false,
				input: ["text"],
				cost: undefined as unknown as Model["cost"],
				contextWindow: Number.POSITIVE_INFINITY,
				maxTokens: 0,
			},
		] as unknown as Model[];

		const lines = await renderModelsTable(malformedModels, throwingAuth);
		const rendered = lines.join("\n");
		// Provider lookup cached once across both anthropic models.
		expect(resolveCalls).toBe(1);
		expect(rendered).not.toContain("\x1b");
		expect(rendered).not.toContain("NaN");
		expect(rendered).not.toContain("Infinity");
		expect(rendered).not.toContain(["sk", "ant", "leaked", "secret"].join("-"));
		expect(rendered).toContain("in n/a out n/a");
		expect(rendered).toContain("key: error");
		// Header + separator + 2 valid rows (null skipped, embedded newline collapsed so no forged row).
		expect(lines).toHaveLength(4);
	});

	it("runModelsCommand rejects empty/whitespace/ANSI providers and invalid EZC_LOCAL_BASE_URL without leaking creds", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });

		for (const badProvider of ["", "   ", "constructor", "\x1b[31mbad\x1b[0m\nline"]) {
			const cap = captureIo();
			const code = await runModelsCommand({ provider: badProvider, auth, io: cap.io });
			expect(code).toBe(1);
			expect(cap.stderr).toContain("Unknown provider");
			expect(cap.stderr).not.toContain("\x1b");
		}

		// Explicit `ezc models local` with bad scheme or embedded credentials must fail without calling fetch.
		let fetched = false;
		const neverFetch: FetchLike = async () => {
			fetched = true;
			return Response.json({ data: [] });
		};
		const capBadLocal = captureIo();
		const badCode = await runModelsCommand({
			provider: "local",
			auth,
			io: capBadLocal.io,
			env: { EZC_LOCAL_BASE_URL: ["https://", "user", ":", "topsecret99", "@localhost:11434/v1"].join("") },
			fetch: neverFetch,
		});
		expect(badCode).toBe(1);
		expect(fetched).toBe(false);
		expect(capBadLocal.stderr).toContain("embedded credentials");
		expect(capBadLocal.stderr).not.toContain("topsecret99");

		// Listing all providers with credential-bearing EZC_LOCAL_BASE_URL never leaks password.
		const capAll = captureIo();
		const allCode = await runModelsCommand({
			auth,
			io: capAll.io,
			env: { EZC_LOCAL_BASE_URL: ["https://", "user", ":", "topsecret99", "@localhost:11434/v1"].join("") },
			fetch: neverFetch,
		});
		expect(allCode).toBe(0);
		expect(fetched).toBe(false);
		expect(capAll.stdout).not.toContain("topsecret99");
		expect(capAll.stdout).toContain("invalid EZC_LOCAL_BASE_URL");
	});

	it("resolveModelOrExit handles prototype providers without crashing and validates resolved API keys", async () => {
		const auth = new AuthStorage({ home, platform: "linux", env: {} });
		for (const protoRef of ["constructor/foo", "toString/bar", "__proto__/baz", "valueOf/qux"]) {
			const cap = captureIo();
			const res = await resolveModelOrExit(protoRef, auth, cap.io);
			expect(res).toEqual({ exitCode: 1 });
			expect(cap.stderr).toContain("Unknown model");
		}

		// Stored key with CRLF or non-ASCII chars is rejected with exit 2 and never echoed.
		const dir = join(home, ".ezcross-agent");
		mkdirSync(dir, { recursive: true, mode: 0o700 });
		writeFileSync(
			join(dir, "auth.json"),
			JSON.stringify({ anthropic: { type: "api_key", key: ["sk", "-bad\r\nX-Inject: 1"].join("") } }),
			{ mode: 0o600 },
		);
		const capBadKey = captureIo();
		const badKeyRes = await resolveModelOrExit("anthropic/claude-sonnet-4-5", auth, capBadKey.io);
		expect(badKeyRes).toEqual({ exitCode: 2 });
		expect(capBadKey.stderr).toContain("Invalid API key");
		expect(capBadKey.stderr).not.toContain(["sk", "bad"].join("-"));
		expect(capBadKey.stderr).not.toContain("X-Inject");

		writeFileSync(
			join(dir, "auth.json"),
			JSON.stringify({ anthropic: { type: "api_key", key: "test-api-key\u2014emdash" } }),
			{ mode: 0o600 },
		);
		const capNonAsciiKey = captureIo();
		const nonAsciiRes = await resolveModelOrExit("anthropic/claude-sonnet-4-5", auth, capNonAsciiKey.io);
		expect(nonAsciiRes).toEqual({ exitCode: 2 });
		expect(capNonAsciiKey.stderr).toContain("Invalid API key");
		expect(capNonAsciiKey.stderr).toContain("printable ASCII");
		expect(capNonAsciiKey.stderr).not.toContain("test-api-key");
		expect(capNonAsciiKey.stderr).not.toContain("emdash");

		// Throwing auth.resolveApiKey returns exit 2 and redacts leaked secrets.
		const throwAuth = {
			resolveApiKey: async () => {
				throw new Error(["boom ", "sk", "-ant-leaked-999"].join(""));
			},
		} as unknown as AuthStorage;
		const capThrow = captureIo();
		const throwRes = await resolveModelOrExit("anthropic/claude-sonnet-4-5", throwAuth, capThrow.io);
		expect(throwRes).toEqual({ exitCode: 2 });
		expect(capThrow.stderr).not.toContain(["sk", "ant", "leaked", "999"].join("-"));

		// Local server with ANSI-injected model IDs sanitizes stderr list.
		const evilServer: FetchLike = async () =>
			Response.json({ data: [{ id: "qwen\x1b[31m-evil\x1b[0m" }] });
		const capLocal = captureIo();
		const localRes = await resolveModelOrExit("local/missing", auth, capLocal.io, {
			env: { EZC_LOCAL_BASE_URL: "http://localhost:11434/v1" },
			fetch: evilServer,
		});
		expect(localRes).toEqual({ exitCode: 1 });
		expect(capLocal.stderr).toContain("Available: qwen-evil");
		expect(capLocal.stderr).not.toContain("\x1b");
	});
});

describe("render.ts hardening", () => {
	const traceDir = mkdtempSync(join(tmpdir(), "ezc-render-harden-"));
	afterAll(() => rmSync(traceDir, { recursive: true, force: true }));

	it("truncateSafe never splits UTF-16 surrogate pairs", () => {
		// 116 ASCII 'a' + 1 emoji (2 UTF-16 code units at indices 116..117) + 'zzzz'
		const emoji = "🔋";
		const str = `${"a".repeat(116)}${emoji}zzzz`;
		const truncated = truncateSafe(str, 120);
		expect(truncated.length).toBeLessThanOrEqual(120);
		expect(truncated).toBe(`${"a".repeat(116)}...`);
		// Verify no lone surrogate exists anywhere in the output.
		for (let i = 0; i < truncated.length; i++) {
			const code = truncated.charCodeAt(i);
			expect(code < 0xd800 || code > 0xdfff).toBe(true);
		}

		expect(truncateSafe(`${emoji}abc`, 1)).toBe("");
		expect(truncateSafe("abc", 0)).toBe("");
		expect(truncateSafe("short", 10)).toBe("short");
	});

	it("sanitizeTerminalText and sanitizeInlineText strip ANSI CSI, OSC 52/8, DCS, C1, and control chars", () => {
		const attack = [
			"ok",
			"\x1b[2J\x1b[H",
			"\x1b]52;c;Y2xpcGJvYXJk\x07",
			"\x1b]8;;https://evil.test\x1b\\click\x1b]8;;\x1b\\",
			"\x1bP+q544e\x1b\\",
			"\x9b31mC1\x9b0m",
			"\x00\x07\x08\x7f",
			"line1\r\nline2\tcol\roverwrite",
		].join("");

		const multi = sanitizeTerminalText(attack);
		expect(multi).not.toContain("\x1b");
		expect(multi).not.toContain("\x9b");
		expect(multi).not.toContain("\x07");
		expect(multi).not.toContain("\r");
		expect(multi).not.toContain("Y2xpcGJvYXJk");
		expect(multi).toContain("ok");
		expect(multi).toContain("click");
		expect(multi).toContain("line1\nline2\tcoloverwrite");

		const inline = sanitizeInlineText("a\x1b[31mred\x1b[0m\r\nb\tc\x00d");
		expect(inline).toBe("ared b cd");
	});

	it("safeJsonStringify and compactArgs handle circular, null-prototype, BigInt, throwing getters/toJSON, and depth", () => {
		const circ: Record<string, unknown> = { a: 1 };
		circ.self = circ;
		expect(safeJsonStringify(circ)).toBe('{"a":1,"self":"[Circular]"}');

		// Previously threw uncaught TypeError in `catch { return String(args); }`!
		const nullProtoCirc = Object.create(null) as Record<string, unknown>;
		nullProtoCirc.self = nullProtoCirc;
		expect(compactArgs(nullProtoCirc)).toBe('{"self":"[Circular]"}');

		// Shared non-circular references must NOT be marked [Circular].
		const shared = { x: 42 };
		expect(safeJsonStringify({ a: shared, b: shared })).toBe('{"a":{"x":42},"b":{"x":42}}');

		// BigInt, NaN, Infinity
		expect(safeJsonStringify({ big: 9007199254740993n, nan: Number.NaN, inf: Number.POSITIVE_INFINITY })).toBe(
			'{"big":"9007199254740993","nan":null,"inf":null}',
		);

		// Throwing getter and throwing toJSON
		const badGetter = {};
		Object.defineProperty(badGetter, "boom", {
			enumerable: true,
			get() {
				throw new Error("getter boom");
			},
		});
		expect(safeJsonStringify(badGetter)).toBe('{"boom":"[Unserializable]"}');

		const badToJson = {
			toJSON() {
				throw new Error("toJSON boom");
			},
			toString() {
				throw new Error("toString boom");
			},
		};
		expect(compactArgs(badToJson)).toBe('"[Unserializable]"');
		expect(compactArgs(undefined)).toBe("undefined");

		// Deep nesting capped cleanly without stack overflow.
		let deep: Record<string, unknown> = { leaf: true };
		for (let i = 0; i < 80; i++) deep = { next: deep };
		expect(safeJsonStringify(deep)).toContain("[MaxDepth]");
	});

	it("createSessionRenderer strips split streaming ANSI/OSC sequences, sanitizes tool events, and guards non-finite pending", () => {
		let out = "";
		let err = "";
		const traceFile = join(traceDir, "trace.jsonl");
		const renderer = createSessionRenderer({
			stdout: t => {
				out += t;
			},
			stderr: t => {
				err += t;
			},
			traceFile,
		});

		const deltaEvent = (delta: string) =>
			({
				type: "message_update",
				message: {} as never,
				assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta, partial: {} as never },
			}) as unknown as AgentSessionEvent;

		// Split CSI across 3 chunks, split OSC 52 across 2 chunks, split DCS across 2 chunks.
		renderer.handle(deltaEvent("Hello \x1b"));
		renderer.handle(deltaEvent("[31"));
		renderer.handle(deltaEvent("mworld\x1b[0m \x1b]52;c;"));
		renderer.handle(deltaEvent("c2VjcmV0\x07safe \x1bPfoo"));
		renderer.handle(deltaEvent("bar\x1b\\end"));
		renderer.handle({
			type: "message_end",
			message: {
				role: "assistant",
				content: [{ type: "text", text: "Hello world safe end" }],
			} as never,
		} as unknown as AgentSessionEvent);

		expect(out).toBe("Hello world safe end\n");
		expect(out).not.toContain("\x1b");
		expect(out).not.toContain("c2VjcmV0");

		// Circular null-prototype tool args + ANSI toolName + circular approval input + non-finite audit_status
		out = "";
		const evilArgs = Object.create(null) as Record<string, unknown>;
		evilArgs.self = evilArgs;
		evilArgs.note = "\x1b[31mspoof\nforged";
		renderer.handle({
			type: "tool_execution_start",
			toolCallId: "tc1",
			toolName: "run_\x1b[31mtool\nfake",
			args: evilArgs,
		} as unknown as AgentSessionEvent);
		renderer.handle({
			type: "tool_approval_requested",
			requestId: "r1",
			toolCallId: "tc1",
			toolName: "write_\x1b]52;c;abc\x07tool",
			level: "prompt\r\nFAKE",
			input: evilArgs,
		} as unknown as AgentSessionEvent);
		renderer.handle({
			type: "audit_status",
			sessionId: "s1",
			state: "degraded",
			pending: Number.NaN,
			lastError: "502 \x1b[31mBad Gateway\nExtra",
		} as unknown as AgentSessionEvent);
		renderer.handle({
			type: "audit_status",
			sessionId: "s1",
			state: "degraded",
			pending: -3,
		} as unknown as AgentSessionEvent);

		expect(out).not.toContain("\x1b");
		expect(out).toContain("→ run_tool fake ");
		expect(out).toContain('"[Circular]"');
		expect(out).toContain("? approve write_tool (prompt FAKE) ");
		expect(err).toContain("[audit copy degraded, unknown entries pending: 502 Bad Gateway Extra]\n");
		expect(err).toContain("[audit copy degraded, unknown entries pending]\n");
		expect(err).not.toContain("NaN");
		expect(err).not.toContain("-3");

		// Trace file exists, has 0600 permissions, and every line is valid JSON.
		expect(statSync(traceFile).mode & 0o777).toBe(0o600);
		const traceLines = readFileSync(traceFile, "utf8").trim().split("\n");
		expect(traceLines.length).toBeGreaterThanOrEqual(10);
		for (const line of traceLines) {
			expect(() => JSON.parse(line)).not.toThrow();
		}
	});

	it("createSessionRenderer --json mode handles circular/BigInt events and malformed message_end safely", () => {
		let out = "";
		const renderer = createSessionRenderer({
			stdout: t => {
				out += t;
			},
			json: true,
		});
		const circ: Record<string, unknown> = { n: 42n };
		circ.self = circ;
		renderer.handle({
			type: "tool_execution_start",
			toolCallId: "tc1",
			toolName: "t",
			args: circ,
		} as unknown as AgentSessionEvent);
		const parsed = JSON.parse(out.trim()) as { args: { n: string; self: string } };
		expect(parsed.args).toEqual({ n: "42", self: "[Circular]" });

		// Non-json malformed message_end (non-array content) must not crash.
		let textOut = "";
		const textRenderer = createSessionRenderer({ stdout: t => void (textOut += t) });
		expect(() =>
			textRenderer.handle({
				type: "message_end",
				message: { role: "assistant", content: null as never } as never,
			} as unknown as AgentSessionEvent),
		).not.toThrow();
		expect(textOut).toBe("");
	});

	it("createSessionRenderer buffers 2-byte escape introducers and ST terminators split across streaming chunks", () => {
		const streamChunks = (chunks: readonly string[]): string => {
			let out = "";
			const renderer = createSessionRenderer({ stdout: t => void (out += t) });
			for (const delta of chunks) {
				renderer.handle({
					type: "message_update",
					message: {} as never,
					assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta, partial: {} as never },
				} as unknown as AgentSessionEvent);
			}
			renderer.handle({
				type: "message_end",
				message: { role: "assistant", content: [{ type: "text", text: "Hello  world" }] } as never,
			} as unknown as AgentSessionEvent);
			return out;
		};

		const splitCases: ReadonlyArray<readonly string[]> = [
			["Hello \x1b]", "52;c;c2VjcmV0\x07 world"],
			["Hello \x1b", "]", "52;c;c2VjcmV0\x07 world"],
			["Hello \x1b[", "31m world"],
			["Hello \x1bP", "secret\x1b\\ world"],
			["Hello \x1bX", "secret\x1b\\ world"],
			["Hello \x1b^", "secret\x1b\\ world"],
			["Hello \x1b_", "secret\x1b\\ world"],
			["Hello \x1bPsecret\x1b", "\\ world"],
			["Hello \x1b]8;;https://evil.test\x1b", "\\ world"],
			["Hello \x1b", "P", "secret\x1b", "\\ world"],
			["Hello \x90", "secret\x9c world"],
			["Hello \x98", "secret\x9c world"],
			["Hello \x9e", "secret\x9c world"],
			["Hello \x9f", "secret\x9c world"],
			["Hello \x90secret\x1b", "\\ world"],
			["Hello \x9d52;c;c2VjcmV0\x1b", "\\ world"],
			["Hello \x1b]52;c;c2VjcmV0", "\x9c world"],
		];

		for (const chunks of splitCases) {
			const rendered = streamChunks(chunks);
			expect(rendered).toBe("Hello  world\n");
			expect(rendered).not.toContain("\x1b");
			expect(rendered).not.toContain("secret");
			expect(rendered).not.toContain("c2VjcmV0");
			expect(rendered).not.toContain("evil.test");
		}
	});

	it("sanitizeTerminalText and createSessionRenderer handle adversarial ReDoS escape streams in linear time (<50ms)", () => {
		const adversarialPayloads = [
			`${"\x1b]a".repeat(40_000)}\x07`,
			`${"\x9da".repeat(40_000)}\x07`,
			`${"\x90a".repeat(40_000)}\x9c`,
			`${"\x1bPa".repeat(40_000)}\x1b\\`,
		];

		for (const payload of adversarialPayloads) {
			let out = "";
			const renderer = createSessionRenderer({ stdout: t => void (out += t) });
			const start = performance.now();
			renderer.handle({
				type: "message_update",
				message: {} as never,
				assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta: payload, partial: {} as never },
			} as unknown as AgentSessionEvent);
			const elapsedMs = performance.now() - start;
			expect(elapsedMs).toBeLessThan(50);
			expect(out).toBe("");
			expect(sanitizeTerminalText(payload)).toBe("");
		}

		// Verify 8-bit C1 introducers (DCS/SOS/OSC/PM/APC) and 8-bit ST (\x9c) are stripped cleanly.
		expect(
			sanitizeTerminalText(
				"ok\x90dcs-body\x9c\x98sos-body\x9c\x9epm-body\x9c\x9fapc-body\x9c\x9d52;c;osc-body\x1b\\\x1b]52;c;osc2\x9cdone",
			),
		).toBe("okdone");
	});
});
