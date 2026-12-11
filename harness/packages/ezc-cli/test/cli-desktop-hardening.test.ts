import { describe, expect, it } from "bun:test";
import { EventEmitter } from "node:events";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { AgentSession, AgentSessionEvent, SessionStopReason } from "@ezcross/ezc-harness";
import { makeAsker } from "../src/asker.ts";
import { EvalSetError, parseCases } from "../src/eval/cases.ts";
import { runInteractiveMode } from "../src/interactive-mode.ts";
import {
	createIo,
	formatError,
	type HiddenInputStream,
	type Io,
	readRawHidden,
	safeJsonStringify,
} from "../src/io.ts";
import { runPrintMode } from "../src/print-mode.ts";

const require = createRequire(import.meta.url);
const electronMain = require("../../../../desktop/electron/main.js") as {
	WEB: string;
	API: string;
	SECURE_WEB_PREFERENCES: Record<string, unknown>;
	STATUS_PAGE: (text: string) => string;
	escapeHtml: (text: string) => string;
	formatError: (error: unknown) => string;
	isAllowedAppUrl: (rawUrl: unknown, allowedStatusUrl?: string) => boolean;
	isSafeExternalUrl: (rawUrl: unknown) => boolean;
	openExternalSafe: (
		rawUrl: unknown,
		openExternalFn: (url: string) => unknown,
		log?: (level: string, event: string, details?: Record<string, unknown>) => void,
	) => boolean;
	createNavigationPolicy: (opts: {
		openExternal: (url: string) => unknown;
		getStatusUrl?: () => string | undefined;
		log?: (level: string, event: string, details?: Record<string, unknown>) => void;
	}) => {
		handleWillNavigate: (event: { preventDefault: () => void }, url: string) => string;
		handleWindowOpen: (details: { url: string }) => {
			action: string;
			overrideBrowserWindowOptions?: { webPreferences: Record<string, unknown> };
		};
	};
	stopChildProcess: (
		child: { pid?: number; exitCode: number | null },
		opts?: {
			platform?: string;
			killFn?: (pid: number, signal: string) => void;
			spawnFn?: (cmd: string, args: string[]) => EventEmitter;
			log?: (level: string, event: string, details?: Record<string, unknown>) => void;
		},
	) => boolean;
	probeUp: (url: string, fetchFn?: (url: string, init?: RequestInit) => Promise<unknown>) => Promise<{
		up: boolean;
		error?: string;
	}>;
	parseEnvContent: (content: string) => Record<string, string>;
	envFile: (file: string) => Record<string, string>;
};

const electronTest = require("../../../../desktop/electron/test.js") as {
	portOpen: (
		port: number,
		opts?: {
			host?: string;
			timeoutMs?: number;
			log?: (level: string, event: string, details?: Record<string, unknown>) => void;
		},
	) => Promise<boolean>;
	parsePgrepOutput: (output: string) => string[];
	workers: (opts?: {
		execFileSyncFn?: (cmd: string, args: string[], options?: Record<string, unknown>) => string;
		backendDir?: string;
		log?: (level: string, event: string, details?: Record<string, unknown>) => void;
	}) => string[];
	until: (check: () => boolean | Promise<boolean>, what: string, seconds: number, intervalMs?: number) => Promise<void>;
};

function makeMockIo(overrides: Partial<Io> = {}) {
	let stdout = "";
	let stderr = "";
	const io: Io = {
		stdout: text => {
			stdout += text;
		},
		stderr: text => {
			stderr += text;
		},
		readLine: async () => null,
		readHidden: async () => "",
		confirm: async () => false,
		...overrides,
	};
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

class FakeRawStream extends EventEmitter implements HiddenInputStream {
	isRaw = false;
	rawModes: boolean[] = [];
	paused = 0;
	resumed = 0;
	encoding: BufferEncoding | undefined;
	throwOnEnable = false;
	throwOnRestore = false;

	setRawMode(mode: boolean): void {
		if (mode && this.throwOnEnable) throw new Error("raw mode unavailable");
		if (!mode && this.throwOnRestore) throw new Error("tty already closed");
		this.isRaw = mode;
		this.rawModes.push(mode);
	}

	resume(): void {
		this.resumed += 1;
	}

	pause(): void {
		this.paused += 1;
	}

	setEncoding(encoding: BufferEncoding): void {
		this.encoding = encoding;
	}
}

interface FakeSessionControls {
	session: AgentSession;
	emit: (event: AgentSessionEvent) => void;
	abortCount: () => number;
	closeCount: () => number;
	unsubscribeCount: () => number;
}

function makeFakeSession(options: {
	promptImpl?: (text: string) => Promise<SessionStopReason>;
	closeImpl?: () => Promise<void>;
	abortImpl?: () => void;
	messages?: unknown[];
	model?: { provider: string; id: string } | undefined;
}): FakeSessionControls {
	const listeners = new Set<(event: AgentSessionEvent) => void>();
	let aborts = 0;
	let closes = 0;
	let unsubscribes = 0;

	const session = {
		model: "model" in options ? options.model : { provider: "anthropic", id: "claude-sonnet-4-5" },
		messages: options.messages ?? [],
		subscribe(listener: (event: AgentSessionEvent) => void) {
			listeners.add(listener);
			return () => {
				unsubscribes += 1;
				listeners.delete(listener);
			};
		},
		async prompt(text: string): Promise<SessionStopReason> {
			if (options.promptImpl) return await options.promptImpl(text);
			return "completed";
		},
		abort() {
			aborts += 1;
			options.abortImpl?.();
		},
		async close() {
			closes += 1;
			await options.closeImpl?.();
		},
	} as unknown as AgentSession;

	return {
		session,
		emit: event => {
			for (const listener of listeners) listener(event);
		},
		abortCount: () => aborts,
		closeCount: () => closes,
		unsubscribeCount: () => unsubscribes,
	};
}

describe("desktop/electron/main.js hardening", () => {
	it("enforces hardened BrowserWindow webPreferences", () => {
		expect(electronMain.SECURE_WEB_PREFERENCES).toEqual({
			contextIsolation: true,
			nodeIntegration: false,
			sandbox: true,
			webSecurity: true,
			allowRunningInsecureContent: false,
			webviewTag: false,
		});
		expect(Object.isFrozen(electronMain.SECURE_WEB_PREFERENCES)).toBe(true);
	});

	it("rejects origin-spoofing and unsafe schemes in isAllowedAppUrl and isSafeExternalUrl", () => {
		const statusUrl = `data:text/html;charset=utf-8,${encodeURIComponent(electronMain.STATUS_PAGE("Loading"))}`;
		expect(electronMain.isAllowedAppUrl(`${electronMain.WEB}/dashboard`)).toBe(true);
		expect(electronMain.isAllowedAppUrl(statusUrl, statusUrl)).toBe(true);

		// Prefix/userinfo/port spoofs must never pass as app URLs.
		const spoofedAppUrl = ["http://", "localhost", ":", "3210", "@evil.com/phish"].join("");
		const spoofedExternalUrl = ["https://", "u", ":", "p", "@example.com/"].join("");
		expect(electronMain.isAllowedAppUrl("http://localhost:3210.evil.com/phish")).toBe(false);
		expect(electronMain.isAllowedAppUrl(spoofedAppUrl)).toBe(false);
		expect(electronMain.isAllowedAppUrl("http://localhost:32100/other")).toBe(false);
		expect(electronMain.isAllowedAppUrl("https://localhost:3210/dashboard")).toBe(false);
		expect(electronMain.isAllowedAppUrl("data:text/html,<script>alert(1)</script>", statusUrl)).toBe(false);
		expect(electronMain.isAllowedAppUrl("javascript:alert(1)")).toBe(false);
		expect(electronMain.isAllowedAppUrl("file:///etc/passwd")).toBe(false);
		expect(electronMain.isAllowedAppUrl("not a url")).toBe(false);

		// External URL validation.
		expect(electronMain.isSafeExternalUrl("https://example.com/docs")).toBe(true);
		expect(electronMain.isSafeExternalUrl("http://example.org")).toBe(true);
		expect(electronMain.isSafeExternalUrl(`${electronMain.WEB}/dashboard`)).toBe(false);
		expect(electronMain.isSafeExternalUrl(spoofedExternalUrl)).toBe(false);
		expect(electronMain.isSafeExternalUrl("javascript:alert(1)")).toBe(false);
		expect(electronMain.isSafeExternalUrl("file:///etc/passwd")).toBe(false);
		expect(electronMain.isSafeExternalUrl("ftp://example.com/file")).toBe(false);
		expect(electronMain.isSafeExternalUrl("")).toBe(false);
	});

	it("navigation policy blocks unsafe navigations, opens safe externals, and hardens child windows", async () => {
		const opened: string[] = [];
		const logs: Array<{ level: string; event: string; details?: Record<string, unknown> }> = [];
		const policy = electronMain.createNavigationPolicy({
			openExternal: async url => {
				opened.push(url);
				if (url.includes("reject.example")) throw new Error("xdg-open missing");
			},
			getStatusUrl: () => "data:text/html;charset=utf-8,status-ok",
			log: (level, event, details) => logs.push({ level, event, details }),
		});

		let prevented = 0;
		const event = { preventDefault: () => void (prevented += 1) };

		expect(policy.handleWillNavigate(event, `${electronMain.WEB}/settings`)).toBe("allow");
		expect(policy.handleWillNavigate(event, "data:text/html;charset=utf-8,status-ok")).toBe("allow");
		expect(prevented).toBe(0);

		expect(policy.handleWillNavigate(event, "https://docs.example.com/guide")).toBe("external");
		expect(prevented).toBe(1);
		expect(opened).toEqual(["https://docs.example.com/guide"]);

		expect(policy.handleWillNavigate(event, "javascript:alert(1)")).toBe("blocked");
		expect(policy.handleWillNavigate(event, "file:///etc/passwd")).toBe("blocked");
		expect(prevented).toBe(3);
		expect(logs.some(entry => entry.event === "blocked_navigation")).toBe(true);

		const sameOriginPopup = policy.handleWindowOpen({ url: `${electronMain.WEB}/report` });
		expect(sameOriginPopup.action).toBe("allow");
		expect(sameOriginPopup.overrideBrowserWindowOptions?.webPreferences).toEqual(electronMain.SECURE_WEB_PREFERENCES);

		expect(policy.handleWindowOpen({ url: "https://reject.example/x" })).toEqual({ action: "deny" });
		await Bun.sleep(10);
		expect(logs.some(entry => entry.event === "open_external_failed")).toBe(true);

		expect(policy.handleWindowOpen({ url: "file:///etc/hosts" })).toEqual({ action: "deny" });
		expect(logs.some(entry => entry.event === "blocked_window_open")).toBe(true);
	});

	it("escapes HTML in STATUS_PAGE to prevent markup injection", () => {
		const html = electronMain.STATUS_PAGE('<script>alert("xss")</script>');
		expect(html).not.toContain("<script>");
		expect(html).toContain("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;");
	});

	it("parses env files safely without prototype pollution and handles unreadable files", () => {
		const parsed = electronMain.parseEnvContent('APP_ENV="local"\r\n__proto__=bad\r\nconstructor=bad\r\nPORT=3210\n');
		expect(parsed).toEqual({ APP_ENV: "local", PORT: "3210" });
		expect(Object.hasOwn(parsed, "__proto__")).toBe(false);
		expect(Object.hasOwn(parsed, "constructor")).toBe(false);

		const dir = mkdtempSync(join(tmpdir(), "ezc-electron-env-"));
		try {
			const file = join(dir, ".env.local");
			writeFileSync(file, "APP_MODE='desktop'\n", "utf8");
			expect(electronMain.envFile(file)).toEqual({ APP_MODE: "desktop" });
			// Directory path triggers EISDIR on readFileSync -> returns {} without throwing.
			expect(electronMain.envFile(dir)).toEqual({});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	});

	it("stops child processes cleanly on POSIX and win32 and logs non-ESRCH failures", () => {
		const logs: Array<{ level: string; event: string }> = [];
		const log = (level: string, event: string) => logs.push({ level, event });

		expect(electronMain.stopChildProcess({ pid: undefined, exitCode: null }, { log })).toBe(false);
		expect(electronMain.stopChildProcess({ pid: 42, exitCode: 0 }, { log })).toBe(false);

		const killed: Array<[number, string]> = [];
		expect(
			electronMain.stopChildProcess(
				{ pid: 123, exitCode: null },
				{
					platform: "darwin",
					killFn: (pid, signal) => killed.push([pid, signal]),
					log,
				},
			),
		).toBe(true);
		expect(killed).toEqual([[-123, "SIGTERM"]]);

		// EPERM logs a structured warning rather than silently swallowing.
		expect(
			electronMain.stopChildProcess(
				{ pid: 999, exitCode: null },
				{
					platform: "linux",
					killFn: () => {
						const err = new Error("Operation not permitted") as NodeJS.ErrnoException;
						err.code = "EPERM";
						throw err;
					},
					log,
				},
			),
		).toBe(false);
		expect(logs.some(l => l.event === "child_group_stop_failed")).toBe(true);

		// win32 attaches error listener to taskkill.
		const fakeTaskkill = new EventEmitter();
		expect(
			electronMain.stopChildProcess(
				{ pid: 55, exitCode: null },
				{
					platform: "win32",
					spawnFn: () => fakeTaskkill,
					log,
				},
			),
		).toBe(true);
		fakeTaskkill.emit("error", new Error("taskkill ENOENT"));
		expect(logs.some(l => l.event === "taskkill_failed")).toBe(true);
	});

	it("probeUp returns structured failure detail and formatError handles cycles", async () => {
		expect(await electronMain.probeUp("http://127.0.0.1:1", async () => ({ status: 200 }))).toEqual({
			up: true,
			error: undefined,
		});
		const failed = await electronMain.probeUp("http://127.0.0.1:1", async () => {
			throw new Error("ECONNREFUSED");
		});
		expect(failed).toEqual({ up: false, error: "ECONNREFUSED" });

		const cyclic: Record<string, unknown> = { a: 1 };
		cyclic.self = cyclic;
		expect(electronMain.formatError(cyclic)).toContain("[Circular]");
	});
});

describe("desktop/electron/test.js hardening", () => {
	it("parsePgrepOutput keeps only valid numeric PIDs", () => {
		expect(electronTest.parsePgrepOutput(" 123 \r\n456\nnot-a-pid\n-5\n\n789")).toEqual(["123", "456", "789"]);
	});

	it("workers distinguishes pgrep/lsof exit status 1 from unexpected command failures", () => {
		const logs: Array<{ level: string; event: string }> = [];
		const log = (level: string, event: string) => logs.push({ level, event });

		// pgrep exit 1 = no matches -> quiet empty array.
		const none = electronTest.workers({
			backendDir: "/repo/backend",
			log,
			execFileSyncFn: () => {
				const err = new Error("no match") as Error & { status?: number };
				err.status = 1;
				throw err;
			},
		});
		expect(none).toEqual([]);
		expect(logs).toHaveLength(0);

		// pgrep ENOENT -> logs structured warning.
		electronTest.workers({
			backendDir: "/repo/backend",
			log,
			execFileSyncFn: () => {
				const err = new Error("ENOENT") as NodeJS.ErrnoException;
				err.code = "ENOENT";
				throw err;
			},
		});
		expect(logs.some(entry => entry.event === "pgrep_failed")).toBe(true);

		// Matching worker + unexpected lsof error.
		const found = electronTest.workers({
			backendDir: "/repo/backend",
			log,
			execFileSyncFn: (cmd, args) => {
				if (cmd === "pgrep") return "100\n200\n";
				if (args.includes("100")) return "p100\nfcwd\nn/repo/backend\n";
				throw new Error("lsof permission denied");
			},
		});
		expect(found).toEqual(["100"]);
		expect(logs.some(entry => entry.event === "lsof_failed")).toBe(true);
	});

	it("portOpen detects open and closed local ports without leaking sockets", async () => {
		const server = createServer();
		await new Promise<void>(resolve => server.listen(0, "127.0.0.1", () => resolve()));
		const address = server.address();
		const port = typeof address === "object" && address ? address.port : 0;
		try {
			expect(await electronTest.portOpen(port, { host: "127.0.0.1" })).toBe(true);
		} finally {
			await new Promise<void>(resolve => server.close(() => resolve()));
		}
		expect(await electronTest.portOpen(port, { host: "127.0.0.1" })).toBe(false);
	});

	it("until succeeds when condition turns true and fails cleanly on timeout", async () => {
		let ticks = 0;
		await electronTest.until(() => ++ticks >= 2, "ready", 1, 5);
		expect(ticks).toBe(2);
		await expect(electronTest.until(() => false, "never ready", 0.02, 5)).rejects.toThrow(/never ready/);
	});
});

describe("ezc-cli io.ts hardening", () => {
	it("formatError handles non-Error values, null-prototype objects, cycles, and throwing getters", () => {
		expect(formatError(new Error("boom"))).toBe("boom");
		expect(formatError(new Error(""))).toBe("Error");
		expect(formatError("plain string")).toBe("plain string");
		expect(formatError(42)).toBe("42");
		expect(formatError(null)).toBe("Unknown error (null)");
		expect(formatError(undefined)).toBe("Unknown error (undefined)");
		expect(formatError({ message: "from obj" })).toBe("from obj");

		const nullProto = Object.assign(Object.create(null) as Record<string, unknown>, { code: 500 });
		expect(formatError(nullProto)).toBe('{"code":500}');

		const cyclic: Record<string, unknown> = { label: "loop" };
		cyclic.self = cyclic;
		expect(formatError(cyclic)).toBe('{"label":"loop","self":"[Circular]"}');

		const throwingGetter = Object.defineProperty({}, "message", {
			get() {
				throw new Error("getter exploded");
			},
			enumerable: true,
		});
		expect(formatError(throwingGetter)).toContain("getter exploded");
	});

	it("safeJsonStringify handles cycles, DAG shared refs, BigInt, Error, and throwing getters", () => {
		const shared = { x: 1 };
		expect(safeJsonStringify({ a: shared, b: shared })).toBe('{"a":{"x":1},"b":{"x":1}}');

		const cyclic: Record<string, unknown> = { n: 10n };
		cyclic.self = cyclic;
		expect(safeJsonStringify(cyclic)).toBe('{"n":"10","self":"[Circular]"}');

		const broken = Object.defineProperty({ ok: true }, "bad", {
			enumerable: true,
			get() {
				throw new Error("nope");
			},
		});
		expect(safeJsonStringify(broken)).toBe('{"ok":true,"bad":"[Unreadable: nope]"}');
	});

	it("createIo catches failing async line iterables, logs diagnostics, and yields EOF", async () => {
		async function* brokenLines(): AsyncGenerator<string> {
			yield "first";
			throw new Error("stdin EIO");
		}
		let stderr = "";
		const io = createIo({
			stdout: () => {},
			stderr: text => {
				stderr += text;
			},
			lines: brokenLines(),
		});
		expect(await io.readLine()).toBe("first");
		expect(await io.readLine()).toBeNull();
		expect(await io.readLine()).toBeNull();
		expect(stderr).toContain("stdin EIO");
	});

	it("readRawHidden handles typing, backspace, Ctrl-C, Ctrl-D, EOF, stream errors, and raw-mode cleanup", async () => {
		// Typing + backspace + enter.
		const s1 = new FakeRawStream();
		let out1 = "";
		const p1 = readRawHidden(s1, t => void (out1 += t), () => {});
		s1.emit("data", "sec");
		s1.emit("data", "\u007f");
		s1.emit("data", "ret\r");
		expect(await p1).toBe("seret");
		expect(out1).toBe("\n");
		expect(s1.rawModes).toEqual([true, false]);
		expect(s1.listenerCount("data")).toBe(0);
		expect(s1.listenerCount("error")).toBe(0);
		expect(s1.listenerCount("end")).toBe(0);

		// Ctrl-D resolves buffered text.
		const s2 = new FakeRawStream();
		const p2 = readRawHidden(s2, () => {}, () => {});
		s2.emit("data", "tok\u0004");
		expect(await p2).toBe("tok");
		expect(s2.rawModes).toEqual([true, false]);

		// Stream end resolves instead of hanging forever.
		const s3 = new FakeRawStream();
		const p3 = readRawHidden(s3, () => {}, () => {});
		s3.emit("data", "partial");
		s3.emit("end");
		expect(await p3).toBe("partial");
		expect(s3.rawModes).toEqual([true, false]);

		// Ctrl-C rejects Interrupted and restores raw mode.
		const s4 = new FakeRawStream();
		const p4 = readRawHidden(s4, () => {}, () => {});
		s4.emit("data", "\u0003");
		await expect(p4).rejects.toThrow("Interrupted");
		expect(s4.rawModes).toEqual([true, false]);

		// Stream error logs diagnostic and rejects cleanly.
		const s5 = new FakeRawStream();
		let err5 = "";
		const p5 = readRawHidden(s5, () => {}, t => void (err5 += t));
		s5.emit("error", new Error("EBADF"));
		await expect(p5).rejects.toThrow("EBADF");
		expect(err5).toContain("EBADF");
		expect(s5.rawModes).toEqual([true, false]);

		// setRawMode(true) throwing rejects cleanly and logs diagnostic.
		const s6 = new FakeRawStream();
		s6.throwOnEnable = true;
		let err6 = "";
		await expect(readRawHidden(s6, () => {}, t => void (err6 += t))).rejects.toThrow("raw mode unavailable");
		expect(err6).toContain("raw mode unavailable");

		// setRawMode(false) throwing during cleanup logs diagnostic without breaking resolution.
		const s7 = new FakeRawStream();
		s7.throwOnRestore = true;
		let err7 = "";
		const p7 = readRawHidden(s7, () => {}, t => void (err7 += t));
		s7.emit("data", "ok\n");
		expect(await p7).toBe("ok");
		expect(err7).toContain("tty already closed");
	});
});

describe("ezc-cli asker.ts hardening", () => {
	it("returns cancelled immediately when AbortSignal is already aborted without reading stdin", async () => {
		let readCalled = false;
		const mock = makeMockIo({
			readLine: async () => {
				readCalled = true;
				return "1";
			},
		});
		const controller = new AbortController();
		controller.abort();
		const result = await makeAsker(mock.io)(
			{ toolCallId: "q1", question: "Pick one", options: [{ label: "A" }] },
			controller.signal,
		);
		expect(result).toEqual({ cancelled: true });
		expect(readCalled).toBe(false);
		expect(mock.stdout).toBe("");
	});

	it("handles readLine rejection, huge numeric indices, and removes abort listeners", async () => {
		const mockErr = makeMockIo({
			readLine: async () => {
				throw new Error("broken pipe");
			},
		});
		const resErr = await makeAsker(mockErr.io)({ toolCallId: "q2", question: "Pick?", options: [{ label: "A" }] });
		expect(resErr).toEqual({ cancelled: true });
		expect(mockErr.stderr).toContain("broken pipe");

		// Unsafe integer + zero out-of-range indices re-prompt safely.
		const answers = ["0", "999999999999999999999999999", "1"];
		let added = 0;
		let removed = 0;
		const controller = new AbortController();
		const origAdd = controller.signal.addEventListener.bind(controller.signal);
		const origRemove = controller.signal.removeEventListener.bind(controller.signal);
		controller.signal.addEventListener = ((...args: Parameters<typeof origAdd>) => {
			added += 1;
			return origAdd(...args);
		}) as typeof origAdd;
		controller.signal.removeEventListener = ((...args: Parameters<typeof origRemove>) => {
			removed += 1;
			return origRemove(...args);
		}) as typeof origRemove;

		const mock = makeMockIo({
			readLine: async () => answers.shift() ?? null,
		});
		const res = await makeAsker(mock.io)(
			{ toolCallId: "q3", question: "Pick?", options: [{ label: "First" }] },
			controller.signal,
		);
		expect(res).toEqual({ selected: "First", answeredBy: "cli:user" });
		expect(mock.stdout).toContain("No option 0.");
		expect(mock.stdout).toContain("No option 999999999999999999999999999.");
		expect(added).toBe(1);
		expect(removed).toBe(1);
	});
});

describe("ezc-cli print-mode.ts hardening", () => {
	it("formats non-Error/cyclic prompt rejections, still closes and unsubscribes, and exits 1", async () => {
		const cyclicError: Record<string, unknown> = { status: 503 };
		cyclicError.self = cyclicError;

		const fake = makeFakeSession({
			promptImpl: async () => {
				throw cyclicError;
			},
		});
		const mock = makeMockIo();
		const code = await runPrintMode({ session: fake.session, prompt: "hi", io: mock.io });
		expect(code).toBe(1);
		expect(mock.stderr).toContain("[Circular]");
		expect(fake.closeCount()).toBe(1);
		expect(fake.unsubscribeCount()).toBe(1);
	});

	it("still unsubscribes and exits 1 when session.close throws, and handles cyclic JSON transcripts", async () => {
		const cyclicMsg: Record<string, unknown> = { role: "assistant", content: [{ type: "text", text: "done" }] };
		cyclicMsg.self = cyclicMsg;

		const fake = makeFakeSession({
			messages: [cyclicMsg],
			closeImpl: async () => {
				throw new Error("flush failed");
			},
		});
		const mock = makeMockIo();
		const code = await runPrintMode({ session: fake.session, prompt: "hi", io: mock.io, json: true });
		expect(code).toBe(1);
		expect(mock.stderr).toContain("flush failed");
		expect(mock.stdout).toContain('"type":"transcript"');
		expect(mock.stdout).toContain("[Circular]");
		expect(fake.unsubscribeCount()).toBe(1);
	});

	it("handles SIGINT by aborting the session and cleaning up the signal listener", async () => {
		const beforeListeners = process.listenerCount("SIGINT");
		const gate = Promise.withResolvers<SessionStopReason>();
		const fake = makeFakeSession({
			promptImpl: () => gate.promise,
			abortImpl: () => gate.resolve("aborted"),
		});
		const mock = makeMockIo();
		const run = runPrintMode({ session: fake.session, prompt: "long", io: mock.io });
		process.emit("SIGINT");
		const code = await run;
		expect(code).toBe(1);
		expect(fake.abortCount()).toBe(1);
		expect(mock.stderr).toContain("aborting run");
		expect(process.listenerCount("SIGINT")).toBe(beforeListeners);
	});
});

describe("ezc-cli interactive-mode.ts hardening", () => {
	it("catches initialPrompt and loop non-Error rejections and always unsubscribes when close fails", async () => {
		const lines = ["hello", "/quit"];
		const nullProtoErr = Object.assign(Object.create(null) as Record<string, unknown>, { reason: "null-proto" });
		let calls = 0;
		const fake = makeFakeSession({
			model: undefined,
			promptImpl: async () => {
				calls += 1;
				if (calls === 1) throw nullProtoErr;
				throw { message: "loop failure" };
			},
			closeImpl: async () => {
				throw new Error("close boom");
			},
		});
		const mock = makeMockIo({
			readLine: async () => lines.shift() ?? null,
		});
		const code = await runInteractiveMode({
			session: fake.session,
			io: mock.io,
			initialPrompt: "first",
		});
		expect(code).toBe(0);
		expect(mock.stdout).toContain("unknown/unknown");
		expect(mock.stderr).toContain('{"reason":"null-proto"}');
		expect(mock.stderr).toContain("loop failure");
		expect(mock.stderr).toContain("close boom");
		expect(fake.unsubscribeCount()).toBe(1);
	});

	it("double Ctrl-C while idle immediately unblocks pending readLine and exits cleanly", async () => {
		const beforeListeners = process.listenerCount("SIGINT");
		const neverResolves = new Promise<string | null>(() => {});
		const fake = makeFakeSession({});
		const mock = makeMockIo({
			readLine: () => neverResolves,
		});

		const run = runInteractiveMode({ session: fake.session, io: mock.io });
		await Bun.sleep(5);
		process.emit("SIGINT");
		expect(mock.stderr).toContain("Ctrl-C again to exit");
		process.emit("SIGINT");
		expect(await run).toBe(0);
		expect(fake.closeCount()).toBe(1);
		expect(fake.unsubscribeCount()).toBe(1);
		expect(process.listenerCount("SIGINT")).toBe(beforeListeners);
	});

	it("double Ctrl-C while busy aborts and exits even if session.abort throws", async () => {
		const gate = Promise.withResolvers<SessionStopReason>();
		let prompts = 0;
		const lines = ["run-task", "should-not-run"];
		const fake = makeFakeSession({
			promptImpl: async () => {
				prompts += 1;
				return await gate.promise;
			},
			abortImpl: () => {
				throw new Error("abort glitch");
			},
		});
		const mock = makeMockIo({
			readLine: async () => lines.shift() ?? null,
		});

		const run = runInteractiveMode({ session: fake.session, io: mock.io });
		await Bun.sleep(10);
		process.emit("SIGINT");
		process.emit("SIGINT");
		gate.resolve("aborted");
		expect(await run).toBe(0);
		expect(prompts).toBe(1);
		expect(mock.stderr).toContain("abort glitch");
		expect(mock.stderr).toContain("^C exiting...");
	});
});

describe("ezc-cli eval/cases.ts hardening", () => {
	const base = {
		id: "case-1",
		category: "followup",
		world: "m1_ok",
		prompt: "Check latest MAE",
		approve: "all",
		expect: { tools_any: ["get_runs"] },
	};

	it("handles UTF-8 BOM and CRLF line endings cleanly", () => {
		const text = `\uFEFF${JSON.stringify(base)}\r\n\r\n${JSON.stringify({ ...base, id: "case-2" })}\r\n`;
		const parsed = parseCases(text, "bom.jsonl");
		expect(parsed.map(c => c.id)).toEqual(["case-1", "case-2"]);
	});

	it("surfaces underlying JSON and RegExp syntax errors without silent catches", () => {
		expect(() => parseCases("{bad", "bad.jsonl")).toThrow(/bad\.jsonl:1: not valid JSON \(.+\)/);
		expect(() =>
			parseCases(JSON.stringify({ ...base, expect: { answer_matches: ["[unclosed"] } }), "re.jsonl"),
		).toThrow(/not a valid regex \(.+\)/);
	});

	it("rejects prototype-polluting keys, unsafe integers, and non-string input", () => {
		expect(() => parseCases(null as unknown as string, "nil.jsonl")).toThrow(EvalSetError);

		const protoTop = '{"__proto__":{"polluted":true},"id":"a","category":"followup","world":"m1_ok","prompt":"p","approve":"all","expect":{}}';
		expect(() => parseCases(protoTop, "proto.jsonl")).toThrow(/unknown key "__proto__"/);

		const protoArg = '{"id":"a","category":"followup","world":"m1_ok","prompt":"p","approve":"all","expect":{"args":{"__proto__":{"x":1}}}}';
		expect(() => parseCases(protoArg, "proto-arg.jsonl")).toThrow(/invalid key expect\.args\.__proto__/);

		const protoOutcome = '{"id":"a","category":"followup","world":"m1_ok","prompt":"p","approve":"all","expect":{"outcome":{"constructor":"ok"}}}';
		expect(() => parseCases(protoOutcome, "proto-out.jsonl")).toThrow(/invalid key expect\.outcome\.constructor/);

		const unsafeInt = JSON.stringify({ ...base, expect: { posts: { run: 1e30 } } });
		expect(() => parseCases(unsafeInt, "unsafe.jsonl")).toThrow(/non-negative integer/);

		const unsafeApprovals = JSON.stringify({ ...base, expect: { approvals: { count: 1e30 } } });
		expect(() => parseCases(unsafeApprovals, "unsafe-app.jsonl")).toThrow(/non-negative integer/);
	});
});
