import { describe, expect, it } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { AgentMessage } from "@ezcross/ezc-core";
import {
	type AppendEntriesResult,
	type AuditSinkClient,
	type AuditSinkErrorEvent,
	type AuditStatus,
	createBackendAuditSink,
	type ExtensionContext,
	type SessionEntry,
	SessionLog,
	type SessionLogCorruptLine,
	SessionLogError,
	type SessionSummary,
	restoreSession,
	sanitizeEntry,
} from "../src/index.ts";
import { type ExtensionHookError, ExtensionRunner } from "../src/extensions/runner.ts";
import { tempSessionFile } from "./fixtures.ts";

class RecordingAuditClient implements AuditSinkClient {
	posts: Array<{ sessionId: string; entries: Array<{ seq: number; entry: unknown }> }> = [];
	summaryResult: SessionSummary | undefined;
	summaryError: Error | undefined;
	divergentResult: number[] = [];

	async getSessionSummary(): Promise<SessionSummary> {
		if (this.summaryError) throw this.summaryError;
		if (!this.summaryResult) {
			return {
				session_id: "s-1",
				started_at: "2026-01-01T00:00:00Z",
				entry_count: 0,
				last_seq: 0,
				last_entry_at: "2026-01-01T00:00:00Z",
				last_outcome: null,
			};
		}
		return this.summaryResult;
	}

	async appendSessionEntries(
		sessionId: string,
		body: { entries: Array<{ seq: number; entry: unknown }> },
	): Promise<AppendEntriesResult> {
		this.posts.push({ sessionId, entries: body.entries });
		return {
			accepted: body.entries.length,
			duplicates: 0,
			divergent: this.divergentResult,
			last_seq: body.entries.at(-1)?.seq ?? 0,
		};
	}
}

const FAST = { debounceMs: 5, backoffMinMs: 5, backoffMaxMs: 20, requestTimeoutMs: 200, random: () => 0 } as const;
const ctxStub = {} as ExtensionContext;

describe("audit-sink hardening", () => {
	it("sanitizeEntry handles cycles, BigInt, non-finite numbers, depth overflow, throwing getters, and prototype keys", () => {
		const cyclic: Record<string, unknown> = { ok: 1, nan: Number.NaN, inf: Number.POSITIVE_INFINITY, big: 42n };
		cyclic.self = cyclic;
		Object.defineProperty(cyclic, "boom", {
			enumerable: true,
			get() {
				throw new Error("getter exploded");
			},
		});
		const throwingToJson = {
			toJSON() {
				throw new Error("toJSON exploded");
			},
		};

		let deep: Record<string, unknown> = { leaf: "bottom" };
		for (let i = 0; i < 80; i++) deep = { next: deep };

		const poisoned = JSON.parse('{"__proto__":{"polluted":true},"constructor":{"bad":1},"safe":"yes"}') as Record<string, unknown>;

		const entry: SessionEntry = {
			type: "custom",
			id: "s:1",
			parentId: null,
			timestamp: "2026-01-01T00:00:00Z",
			customType: "test",
			data: { cyclic, throwingToJson, deep, poisoned },
		};

		const out = sanitizeEntry(entry) as {
			data: {
				cyclic: { ok: number; nan: null; inf: null; big: string; self: string; boom: string };
				throwingToJson: string;
				deep: unknown;
				poisoned: Record<string, unknown>;
			};
		};

		expect(out.data.cyclic.ok).toBe(1);
		expect(out.data.cyclic.nan).toBeNull();
		expect(out.data.cyclic.inf).toBeNull();
		expect(out.data.cyclic.big).toBe("42");
		expect(out.data.cyclic.self).toBe("[circular]");
		expect(out.data.cyclic.boom).toBe("[unreadable]");
		expect(out.data.throwingToJson).toBe("[unreadable]");
		expect(JSON.stringify(out.data.deep)).toContain("[max-depth]");
		expect(Object.hasOwn(out.data.poisoned, "__proto__")).toBe(false);
		expect(Object.hasOwn(out.data.poisoned, "constructor")).toBe(false);
		expect(out.data.poisoned.safe).toBe("yes");
		expect(({} as Record<string, unknown>).polluted).toBeUndefined();
	});

	it("sanitizeEntry redacts GitHub, AWS, PEM, Basic auth, and URL credentials while keeping sk-short", () => {
		const gh = "ghp_1234567890abcdefghij1234567890";
		const aws = "AKIAIOSFODNN7EXAMPLE";
		const pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n-----END RSA PRIVATE KEY-----";
		const basic = "Basic dXNlcjpzZWNyZXQ=";
		const urlCreds = "https://alice:supersecret@api.example.com/v1";

		const entry: SessionEntry = {
			type: "custom",
			id: "s:1",
			parentId: null,
			timestamp: "2026-01-01T00:00:00Z",
			customType: "secrets",
			data: { text: `${gh} ${aws} ${pem} ${basic} ${urlCreds} sk-short` },
		};

		const serialized = JSON.stringify(sanitizeEntry(entry));
		for (const secret of [gh, aws, "MIIEpAIBAAKCAQEA", "dXNlcjpzZWNyZXQ=", "supersecret"]) {
			expect(serialized).not.toContain(secret);
		}
		expect(serialized).toContain("https://[redacted]@api.example.com/v1");
		expect(serialized).toContain("sk-short");
	});

	it("halts and reports structured attach error when session log path is a symlink or NUL-injected", async () => {
		const dir = mkdtempSync(join(tmpdir(), "ezc-audit-sym-"));
		const realFile = join(dir, "real.jsonl");
		const linkFile = join(dir, "link.jsonl");
		writeFileSync(realFile, '{"type":"session","version":1,"id":"s-1","timestamp":"x"}\n');
		symlinkSync(realFile, linkFile);

		const client = new RecordingAuditClient();
		const errors: AuditSinkErrorEvent[] = [];
		const sink = createBackendAuditSink({ client, ...FAST, onError: e => errors.push(e) });
		const fakeLog = {
			file: linkFile,
			header: { type: "session", version: 1, id: "s-1", timestamp: "x" },
			entries: [],
			onAppend: () => () => {},
		} as unknown as SessionLog;

		sink.attach(fakeLog);
		await sink.flush();

		expect(client.posts).toHaveLength(0);
		expect(sink.status().state).toBe("degraded");
		expect(sink.status().lastError).toContain("symlink");
		expect(errors.some(e => e.source === "attach" && e.message.includes("symlink"))).toBe(true);
		await sink.close();

		const nulErrors: AuditSinkErrorEvent[] = [];
		const nulSink = createBackendAuditSink({ client, ...FAST, onError: e => nulErrors.push(e) });
		nulSink.attach({ ...fakeLog, file: `${realFile}\0evil` } as unknown as SessionLog);
		expect(nulSink.status().state).toBe("degraded");
		expect(nulErrors.some(e => e.source === "attach" && e.message.includes("NUL"))).toBe(true);
		await nulSink.close();
	});

	it("reports throwing status listeners via onError without breaking other listeners or failing close", async () => {
		const client = new RecordingAuditClient();
		client.summaryError = new Error("backend unreachable");
		const errors: AuditSinkErrorEvent[] = [];
		const seen: AuditStatus[] = [];

		const sink = createBackendAuditSink({ client, ...FAST, onError: e => errors.push(e) });
		sink.subscribe(() => {
			throw new Error("broken observer");
		});
		sink.subscribe(status => seen.push(status));

		const log = SessionLog.create(tempSessionFile(), "s-listener");
		log.appendCustom("note", { ok: true });
		sink.attach(log);
		await sink.flush();

		expect(seen).toHaveLength(1);
		expect(seen[0]?.state).toBe("degraded");
		expect(errors.some(e => e.source === "listener" && e.message.includes("broken observer"))).toBe(true);
		await Promise.all([sink.close(), sink.close()]);
	});

	it("rejects non-integer / negative backend last_seq and tolerates non-finite timer/random options", async () => {
		const client = new RecordingAuditClient();
		client.summaryResult = {
			session_id: "s-1",
			started_at: "x",
			entry_count: 1,
			last_seq: -3,
			last_entry_at: "x",
			last_outcome: null,
		};
		const errors: AuditSinkErrorEvent[] = [];
		const sink = createBackendAuditSink({
			client,
			debounceMs: Number.NaN,
			backoffMinMs: Number.POSITIVE_INFINITY,
			backoffMaxMs: -10,
			requestTimeoutMs: Number.NaN,
			random: () => Number.NaN,
			onError: e => errors.push(e),
		});
		const log = SessionLog.create(tempSessionFile(), "s-bad-seq");
		log.appendCustom("note", { a: 1 });
		sink.attach(log);
		await sink.flush({ timeoutMs: Number.NaN });

		expect(client.posts).toHaveLength(0);
		expect(sink.status().state).toBe("degraded");
		expect(sink.status().lastError).toContain("invalid backend summary last_seq");
		expect(errors.some(e => e.source === "reconcile")).toBe(true);
		await sink.close();
	});
});

describe("session-log hardening", () => {
	it("refuses symlinks on create, open, and post-open symlink swap before append", () => {
		const dir = mkdtempSync(join(tmpdir(), "ezc-log-sym-"));
		const target = join(dir, "target.jsonl");
		const link = join(dir, "link.jsonl");
		writeFileSync(target, '{"type":"session","version":1,"id":"t","timestamp":"x"}\n');
		symlinkSync(target, link);

		expect(() => SessionLog.create(link, "s-1")).toThrow(SessionLogError);
		expect(() => SessionLog.open(link)).toThrow(/symlink/i);

		const realLogPath = join(dir, "real.jsonl");
		const log = SessionLog.create(realLogPath, "s-swap");
		log.appendCustom("ok", { n: 1 });

		// Swap the file underneath the log with a symlink.
		unlinkSync(realLogPath);
		symlinkSync(target, realLogPath);
		expect(() => log.appendCustom("after-swap", { n: 2 })).toThrow(/symlink/i);
		expect(log.entries).toHaveLength(1);
	});

	it("enforces baseDir boundary against path traversal and symlinked parent escapes before mkdir", () => {
		const root = mkdtempSync(join(tmpdir(), "ezc-log-boundary-"));
		const baseDir = join(root, "allowed");
		const outsideDir = join(root, "outside");
		mkdirSync(baseDir, { recursive: true });
		mkdirSync(outsideDir, { recursive: true });

		expect(() => SessionLog.create(join(baseDir, "..", "outside", "escape.jsonl"), "s-1", { baseDir })).toThrow(/escapes base directory/i);

		const linkParent = join(baseDir, "sneaky");
		symlinkSync(outsideDir, linkParent);
		const nestedOutside = join(outsideDir, "never-created");
		expect(() => SessionLog.create(join(linkParent, "never-created", "escape.jsonl"), "s-2", { baseDir })).toThrow(/escapes base directory via symlink/i);
		expect(existsSync(nestedOutside)).toBe(false);

		const okFile = join(baseDir, "nested", "good.jsonl");
		const okLog = SessionLog.create(okFile, "s-ok", { baseDir });
		okLog.appendCustom("ok", { v: 1 });
		expect(SessionLog.open(okFile, { baseDir }).entries).toHaveLength(1);
	});

	it("recovers corrupt and truncated JSONL lines explicitly when recoverCorruptLines is enabled", () => {
		const file = tempSessionFile();
		const lines = [
			'{"type":"session","version":1,"id":"rec","timestamp":"2026-01-01T00:00:00Z"}',
			'{"type":"model_change","id":"rec:1","parentId":null,"timestamp":"t1","provider":"p","modelId":"m1"}',
			"",
			'{"type":"custom","id":"rec:2",', // truncated JSON on line 4
			'{"type":"unknown_type","id":"rec:3","parentId":"rec:1","timestamp":"t3"}', // invalid type on line 5
			'{"type":"custom","id":"rec:7","parentId":"rec:1","timestamp":"t7","customType":"note","data":{"v":7}}',
		];
		writeFileSync(file, `${lines.join("\n")}\n`);

		// Strict default reports accurate physical line number (line 4, after blank line 3).
		expect(() => SessionLog.open(file)).toThrow(":4: not valid JSON");

		const warnings: SessionLogCorruptLine[] = [];
		const recovered = SessionLog.open(file, {
			recoverCorruptLines: true,
			onCorruptLine: w => warnings.push(w),
		});

		expect(recovered.entries).toHaveLength(2);
		expect(recovered.corruptLineCount).toBe(2);
		expect(recovered.corruptLines.map(c => c.line)).toEqual([4, 5]);
		expect(warnings).toEqual([...recovered.corruptLines]);

		// Next appended entry must not collide with recovered entry id rec:7.
		const next = recovered.appendCustom("after_recovery", { ok: true });
		expect(next.id).toBe("rec:8");
		expect(next.parentId).toBe("rec:7");
	});

	it("strips prototype-pollution keys on open, enforces maxFileBytes, and keeps state intact on serialization failure", () => {
		const file = tempSessionFile();
		writeFileSync(
			file,
			[
				'{"type":"session","version":1,"id":"proto","timestamp":"t0","__proto__":{"pwn":true}}',
				'{"type":"custom","id":"proto:1","parentId":null,"timestamp":"t1","customType":"note","data":{"__proto__":{"polluted":true},"constructor":{"bad":1},"safe":"ok"}}',
			].join("\n") + "\n",
		);

		expect(() => SessionLog.open(file, { maxFileBytes: 10 })).toThrow(/exceeds maximum size/i);

		const log = SessionLog.open(file);
		const data = (log.entries[0] as { data: Record<string, unknown> }).data;
		expect(Object.hasOwn(data, "__proto__")).toBe(false);
		expect(Object.hasOwn(data, "constructor")).toBe(false);
		expect(data.safe).toBe("ok");
		expect(({} as Record<string, unknown>).polluted).toBeUndefined();
		expect(restoreSession(log)).toEqual({ sessionId: "proto", messages: [], modelId: undefined, provider: undefined });

		const beforeDisk = readFileSync(file, "utf8");
		const cyclic: Record<string, unknown> = {};
		cyclic.self = cyclic;
		expect(() => log.appendCustom("bad", cyclic)).toThrow(SessionLogError);
		expect(log.entries).toHaveLength(1);
		expect(readFileSync(file, "utf8")).toBe(beforeDisk);

		// Sequence did not drift on failed write.
		const next = log.appendCustom("good", { n: 2 });
		expect(next.id).toBe("proto:2");
	});

	it("isolates throwing onAppend listeners, tracks listenerErrorCount, and reports via onListenerError", () => {
		const reported: Array<{ msg: string; seq: number }> = [];
		const file = tempSessionFile();
		const log = SessionLog.create(file, "s-listen", {
			onListenerError: (err, _entry, seq) => {
				reported.push({ msg: err instanceof Error ? err.message : String(err), seq });
			},
		});

		const healthy: number[] = [];
		log.onAppend(() => {
			throw new Error("observer crash");
		});
		log.onAppend((_entry, seq) => {
			healthy.push(seq);
		});

		log.appendCustom("ping", { ok: true });

		expect(log.entries).toHaveLength(1);
		expect(log.listenerErrorCount).toBe(1);
		expect(reported).toEqual([{ msg: "observer crash", seq: 1 }]);
		expect(healthy).toEqual([1]);
	});
});

describe("ExtensionRunner hardening", () => {
	it("isolates sync and async errors in notify while preserving order, and keeps session_start fatal", async () => {
		const errors: ExtensionHookError[] = [];
		const runner = new ExtensionRunner({ onError: e => errors.push(e) });
		const order: string[] = [];

		runner.add("turn_end", () => {
			order.push("first");
		});
		runner.add("turn_end", () => {
			order.push("sync-throw");
			throw new Error("sync boom");
		});
		runner.add("turn_end", async () => {
			order.push("async-reject");
			throw new Error("async boom");
		});
		runner.add("turn_end", () => {
			order.push("last");
		});

		await runner.notify("turn_end", { type: "turn_end", turnIndex: 0, message: {} as never, toolResults: [] }, ctxStub);

		expect(order).toEqual(["first", "sync-throw", "async-reject", "last"]);
		expect(errors.map(e => `${e.event}#${e.handlerIndex}:${e.message}`)).toEqual([
			"turn_end#1:sync boom",
			"turn_end#2:async boom",
		]);
		expect(runner.errors).toHaveLength(2);

		runner.add("session_start", () => {
			throw new Error("fatal startup error");
		});
		await expect(runner.notify("session_start", { type: "session_start", sessionId: "s-1" }, ctxStub)).rejects.toThrow(
			"fatal startup error",
		);
		expect(runner.errors.at(-1)?.event).toBe("session_start");
	});

	it("toolCall fails closed on throwing/rejected hooks and ignores malformed return shapes", async () => {
		const errors: ExtensionHookError[] = [];
		const runner = new ExtensionRunner({ onError: e => errors.push(e) });

		runner.add("tool_call", (() => "not-an-object") as never);
		runner.add("tool_call", (() => ({ input: ["bad-array"] })) as never);
		runner.add("tool_call", e => ({ input: { ...e.input, validated: true } }));
		const ok = await runner.toolCall({ type: "tool_call", toolCallId: "1", toolName: "read_data", input: { a: 1 } }, ctxStub);
		expect(ok).toEqual({ input: { a: 1, validated: true } });
		expect(errors).toHaveLength(2);

		let afterThrowRan = false;
		runner.add("tool_call", async () => {
			throw new Error("policy engine crashed");
		});
		runner.add("tool_call", () => {
			afterThrowRan = true;
			return undefined;
		});

		const blocked = await runner.toolCall({ type: "tool_call", toolCallId: "2", toolName: "write_task", input: {} }, ctxStub);
		expect(blocked).toEqual({ block: true, reason: "Extension hook failed for write_task: policy engine crashed" });
		expect(afterThrowRan).toBe(false);
	});

	it("toolResult and context isolate throwing/non-compliant hooks and preserve chaining order", async () => {
		const errors: ExtensionHookError[] = [];
		const runner = new ExtensionRunner({ onError: e => errors.push(e) });

		runner.add("tool_result", () => ({ content: [{ type: "text", text: "step1" }] }));
		runner.add("tool_result", async () => {
			throw new Error("result hook failed");
		});
		runner.add("tool_result", (() => ({ content: "not-an-array", isError: "nope" })) as never);
		runner.add("tool_result", e => ({
			content: [...e.content, { type: "text", text: "step2" }],
			isError: true,
		}));

		const res = await runner.toolResult(
			{
				type: "tool_result",
				toolCallId: "c1",
				toolName: "peek",
				input: {},
				content: [{ type: "text", text: "raw" }],
				details: undefined,
				isError: false,
			},
			ctxStub,
		);

		expect(res?.content).toEqual([
			{ type: "text", text: "step1" },
			{ type: "text", text: "step2" },
		]);
		expect(res?.isError).toBe(true);

		const msg = (text: string): AgentMessage => ({ role: "user", content: text, timestamp: 0 });
		runner.add("context", e => ({ messages: [...e.messages, msg("b")] }));
		runner.add("context", () => {
			throw new Error("context hook boom");
		});
		runner.add("context", (() => ({ messages: "invalid" })) as never);
		runner.add("context", e => ({ messages: [...e.messages, msg("c")] }));

		const out = await runner.context([msg("a")], ctxStub);
		expect(out.map(m => (m.role === "user" ? m.content : ""))).toEqual(["a", "b", "c"]);
		expect(errors.length).toBeGreaterThanOrEqual(4);
	});

	it("validates handler registration and snapshots handlers during dispatch", async () => {
		const runner = new ExtensionRunner();
		expect(() => runner.add("turn_end", "not-fn" as never)).toThrow(TypeError);

		let addedCalls = 0;
		runner.add("turn_end", () => {
			runner.add("turn_end", () => {
				addedCalls += 1;
			});
		});

		await runner.notify("turn_end", { type: "turn_end", turnIndex: 0, message: {} as never, toolResults: [] }, ctxStub);
		expect(addedCalls).toBe(0);
		await runner.notify("turn_end", { type: "turn_end", turnIndex: 1, message: {} as never, toolResults: [] }, ctxStub);
		expect(addedCalls).toBe(1);
	});
});
