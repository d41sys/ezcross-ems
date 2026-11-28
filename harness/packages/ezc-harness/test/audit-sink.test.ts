import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import {
	type AppendEntriesResult,
	type AuditSinkClient,
	type AuditStatus,
	BackendError,
	createBackendAuditSink,
	MAX_BATCH_ENTRIES,
	MAX_STRING_CHARS,
	type SessionEntry,
	SessionLog,
	type SessionSummary,
} from "../src/index.ts";
import { tempSessionFile } from "./fixtures.ts";

/** What the sink posts is a sanitized JSON copy of a log entry; tests read it back with the entry's shape. */
function asEntry(value: unknown): SessionEntry {
	return value as SessionEntry;
}

interface Posted {
	sessionId: string;
	/** The body exactly as posted. */
	body: object;
	entries: Array<{ seq: number; entry: unknown }>;
}

/** Programmable stand-in for the backend's two audit routes. */
class FakeAuditClient implements AuditSinkClient {
	posts: Posted[] = [];
	summaryCalls = 0;
	/** Seq → stored entry id, as the backend would hold it. */
	stored = new Map<number, string>();
	summary: () => SessionSummary | undefined = () => undefined;
	/** Return an error to fail this call; `undefined` lets it succeed. */
	failPost: (posted: Posted, call: number) => Error | undefined = () => undefined;
	failSummary: () => Error | undefined = () => undefined;
	divergent: (seq: number) => boolean = () => false;
	hang = false;

	async getSessionSummary(_id: string): Promise<SessionSummary> {
		this.summaryCalls += 1;
		const error = this.failSummary();
		if (error) throw error;
		const summary = this.summary();
		if (!summary) throw new BackendError(404, "Session not found");
		return summary;
	}

	async appendSessionEntries(sessionId: string, body: { entries: Array<{ seq: number; entry: unknown }> }, signal?: AbortSignal): Promise<AppendEntriesResult> {
		const posted: Posted = { sessionId, body, entries: body.entries };
		if (this.hang) await new Promise<never>((_, reject) => signal?.addEventListener("abort", () => reject(new Error("aborted"))));
		this.posts.push(posted);
		const error = this.failPost(posted, this.posts.length);
		if (error) throw error;
		const divergent = body.entries.filter(e => this.divergent(e.seq)).map(e => e.seq);
		let accepted = 0;
		for (const { seq, entry } of body.entries) {
			if (divergent.includes(seq) || this.stored.has(seq)) continue;
			this.stored.set(seq, asEntry(entry).id);
			accepted += 1;
		}
		return { accepted, duplicates: body.entries.length - accepted - divergent.length, divergent, last_seq: Math.max(0, ...this.stored.keys()) };
	}

	get sentSeqs(): number[] {
		return this.posts.flatMap(p => p.entries.map(e => e.seq));
	}
}

const FAST = { debounceMs: 5, backoffMinMs: 5, backoffMaxMs: 20, requestTimeoutMs: 200, random: () => 0 } as const;

function newLog(id = "user-1-abc"): SessionLog {
	return SessionLog.create(tempSessionFile(`${crypto.randomUUID()}.jsonl`), id);
}

function addMessages(log: SessionLog, count: number, text = "hello"): void {
	for (let i = 0; i < count; i++) log.appendCustom("note", { text: `${text} ${i}` });
}

/** Polls a condition. The sink's debounce and backoff are real timers by design, so these tests wait on them. */
async function until(condition: () => boolean, ms = 2000): Promise<void> {
	const deadline = Date.now() + ms;
	while (!condition()) {
		if (Date.now() > deadline) throw new Error("condition not met in time");
		await Bun.sleep(2);
	}
}

function summaryOf(lastSeq: number): SessionSummary {
	return { session_id: "user-1-abc", started_at: "x", entry_count: lastSeq, last_seq: lastSeq, last_entry_at: "x", last_outcome: null };
}

describe("AuditSink sending", () => {
	it("sends the log in order in batches of at most 100 and coalesces appends within the debounce", async () => {
		const client = new FakeAuditClient();
		const log = newLog();
		addMessages(log, 249);
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();

		expect(client.sentSeqs).toEqual(Array.from({ length: 249 }, (_, i) => i + 1));
		expect(client.posts.map(p => p.entries.length)).toEqual([100, 100, 49]);
		expect(Math.max(...client.posts.map(p => p.entries.length))).toBeLessThanOrEqual(MAX_BATCH_ENTRIES);
		expect(client.posts[0]!.sessionId).toBe("user-1-abc");
		// The backend derives the session start from the first entry, so the body carries only `entries`.
		expect(Object.keys(client.posts[0]!.body)).toEqual(["entries"]);

		const before = client.posts.length;
		addMessages(log, 3);
		addMessages(log, 2);
		await until(() => client.sentSeqs.length === 254);
		expect(client.posts.length).toBe(before + 1);
		expect(client.posts.at(-1)!.entries.map(e => e.seq)).toEqual([250, 251, 252, 253, 254]);
		expect(sink.status()).toEqual({ state: "ok", pending: 0, skipped: 0 });
		await sink.close();
	});

	it("forwards entries from every append path, not just messages", async () => {
		const client = new FakeAuditClient();
		const log = newLog();
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		log.appendModelChange("test", "m-1");
		log.appendMessage({ role: "user", content: [{ type: "text", text: "hi" }], timestamp: 1 });
		log.appendCustom("tool_approval", { approved: true });
		await sink.flush();
		expect(client.posts.flatMap(p => p.entries.map(e => asEntry(e.entry).type))).toEqual(["model_change", "message", "custom"]);
		await sink.close();
	});
});

describe("AuditSink failure handling", () => {
	it("retries after a 503, reports degraded then ok exactly once each, and loses nothing", async () => {
		const client = new FakeAuditClient();
		client.failPost = (_p, call) => (call <= 2 ? new BackendError(503, "down") : undefined);
		const log = newLog();
		addMessages(log, 3);
		const sink = createBackendAuditSink({ client, ...FAST });
		const seen: AuditStatus[] = [];
		sink.subscribe(status => seen.push(status));
		sink.attach(log);

		await until(() => client.stored.size === 3);
		await until(() => sink.status().state === "ok");
		expect([...client.stored.keys()]).toEqual([1, 2, 3]);
		expect(seen.map(s => s.state)).toEqual(["degraded", "ok"]);
		expect(seen[0]).toMatchObject({ state: "degraded", pending: 3, lastError: "backend 503: down" });
		expect(seen[1]).toMatchObject({ state: "ok", pending: 0 });
		await sink.close();
	});

	it("treats 401, 429 and network errors as retryable", async () => {
		for (const error of [new BackendError(401, "Invalid token"), new BackendError(429, "slow down"), new TypeError("fetch failed")]) {
			const client = new FakeAuditClient();
			let failed = false;
			client.failPost = () => (failed ? undefined : ((failed = true), error));
			const log = newLog();
			addMessages(log, 2);
			const sink = createBackendAuditSink({ client, ...FAST });
			sink.attach(log);
			await until(() => client.stored.size === 2);
			expect(sink.status().skipped).toBe(0);
			await sink.close();
		}
	});

	it("keeps the backlog while offline and sends exactly the backlog once the backend is back", async () => {
		const client = new FakeAuditClient();
		let online = false;
		client.failPost = () => (online ? undefined : new TypeError("fetch failed"));
		const log = newLog();
		addMessages(log, 5);
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await until(() => client.posts.length >= 2);
		addMessages(log, 2); // appended while offline
		expect(sink.status()).toMatchObject({ state: "degraded", pending: 7 });
		expect(client.stored.size).toBe(0);

		online = true;
		await until(() => client.stored.size === 7);
		expect([...client.stored.keys()]).toEqual([1, 2, 3, 4, 5, 6, 7]);
		await until(() => sink.status().state === "ok");
		await sink.close();
	});

	it("a forced flush retries immediately instead of waiting for the backoff", async () => {
		const client = new FakeAuditClient();
		let online = false;
		client.failPost = () => (online ? undefined : new TypeError("fetch failed"));
		const log = newLog();
		addMessages(log, 2);
		const sink = createBackendAuditSink({ client, ...FAST, backoffMinMs: 60_000, backoffMaxMs: 60_000 });
		sink.attach(log);
		await until(() => sink.status().state === "degraded");
		online = true;
		await sink.flush();
		expect(client.stored.size).toBe(2);
		expect(sink.status().state).toBe("ok");
		await sink.close();
	});

	it("backoff grows from the minimum toward the cap with jitter", async () => {
		const client = new FakeAuditClient();
		const times: number[] = [];
		client.failPost = () => {
			times.push(Date.now());
			return times.length < 6 ? new BackendError(500, "x") : undefined;
		};
		const log = newLog();
		addMessages(log, 1);
		const sink = createBackendAuditSink({ client, ...FAST, backoffMinMs: 20, backoffMaxMs: 80, random: () => 1 });
		sink.attach(log);
		await until(() => client.stored.size === 1);
		const gaps = times.slice(1).map((t, i) => t - times[i]!);
		// 20, 40, 80, 80 ms steps (random=1 → full step); allow scheduler slack.
		expect(gaps[0]!).toBeGreaterThanOrEqual(15);
		expect(gaps[2]!).toBeGreaterThanOrEqual(gaps[0]!);
		expect(Math.max(...gaps)).toBeLessThan(400);
		await sink.close();
	});

	it("skips a poison entry (422) without blocking the entries around it", async () => {
		const client = new FakeAuditClient();
		client.failPost = posted => (posted.entries.some(e => JSON.stringify(e.entry).includes("POISON")) ? new BackendError(422, "too big") : undefined);
		const log = newLog();
		log.appendCustom("note", { text: "a" });
		log.appendCustom("note", { text: "POISON" });
		log.appendCustom("note", { text: "c" });
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();

		expect([...client.stored.keys()]).toEqual([1, 3]);
		expect(sink.status()).toEqual({ state: "ok", pending: 0, skipped: 1 });
		addMessages(log, 1);
		await sink.flush();
		expect([...client.stored.keys()]).toEqual([1, 3, 4]);
		await sink.close();
	});

	it("halts on divergence, never resends, and reports it once", async () => {
		const client = new FakeAuditClient();
		client.divergent = seq => seq === 2;
		const log = newLog();
		addMessages(log, 3);
		const sink = createBackendAuditSink({ client, ...FAST });
		const seen: AuditStatus[] = [];
		sink.subscribe(status => seen.push(status));
		sink.attach(log);
		await sink.flush();

		expect(sink.status()).toMatchObject({ state: "degraded", lastError: "audit divergence at seq 2" });
		const posts = client.posts.length;
		addMessages(log, 2);
		await sink.flush();
		await Bun.sleep(40); // real time: proving that nothing more is sent needs a quiet period
		expect(client.posts.length).toBe(posts);
		expect(seen).toHaveLength(1);
		await sink.close();
	});

	it("halts when the backend already holds more entries than the local log", async () => {
		const client = new FakeAuditClient();
		client.summary = () => summaryOf(9);
		const log = newLog();
		addMessages(log, 3);
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();
		expect(client.posts).toHaveLength(0);
		expect(sink.status().lastError).toContain("audit divergence");
		await sink.close();
	});

	it("flush returns within its timeout when the backend hangs, and the run is not blocked", async () => {
		const client = new FakeAuditClient();
		client.hang = true;
		const log = newLog();
		addMessages(log, 2);
		const sink = createBackendAuditSink({ client, ...FAST, requestTimeoutMs: 5000 });
		sink.attach(log);
		const started = Date.now();
		await sink.flush({ timeoutMs: 60 });
		expect(Date.now() - started).toBeLessThan(500);
		expect(sink.status().pending).toBe(2);
		// Appending still works and never throws.
		expect(() => addMessages(log, 1)).not.toThrow();
		const closed = Date.now();
		await sink.close({ timeoutMs: 60 });
		expect(Date.now() - closed).toBeLessThan(500);
	});

	it("never rejects, whatever the client throws", async () => {
		const log = newLog();
		addMessages(log, 1);
		const client = {
			getSessionSummary: () => {
				throw new Error("sync boom");
			},
			appendSessionEntries: () => Promise.reject("not an error"),
		};
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();
		await sink.close();
		expect(sink.status().state).toBe("degraded");
	});
});

describe("AuditSink reconciliation", () => {
	it("resumes from the backend's last_seq and sends only what follows", async () => {
		const client = new FakeAuditClient();
		client.summary = () => summaryOf(3);
		for (const seq of [1, 2, 3]) client.stored.set(seq, `user-1-abc:${seq}`);
		const log = newLog();
		addMessages(log, 5);
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();
		expect(client.summaryCalls).toBe(1);
		expect(client.sentSeqs).toEqual([4, 5]);
		await sink.close();
	});

	it("treats a 404 summary as nothing stored and sends from seq 1", async () => {
		const client = new FakeAuditClient();
		const log = newLog();
		addMessages(log, 2);
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();
		expect(client.sentSeqs).toEqual([1, 2]);
		await sink.close();
	});

	it("retries the summary when the backend is down at startup, then sends", async () => {
		const client = new FakeAuditClient();
		let calls = 0;
		client.failSummary = () => (++calls < 3 ? new BackendError(503, "down") : undefined);
		const log = newLog();
		addMessages(log, 2);
		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await until(() => client.stored.size === 2);
		expect(client.posts.every(p => p.entries.length > 0)).toBe(true);
		await sink.close();
	});
});

describe("AuditSink scrubbing (copy only)", () => {
	it("redacts keys and tokens, drops image data, cuts long strings, and leaves the local log byte-exact", async () => {
		const client = new FakeAuditClient();
		const log = newLog();
		const jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl";
		const secrets = [
			"sk-ant-api03-abcDEF_123-xyz",
			"sk-abcdefghijklmnopqrstuvwx",
			"Bearer abc.def-123",
			jwt,
		];
		const long = "x".repeat(MAX_STRING_CHARS + 500);
		log.appendMessage({
			role: "user",
			content: [
				{ type: "text", text: `keys: ${secrets.join(" | ")}` },
				{ type: "image", data: "QUJD".repeat(1000), mimeType: "image/png" },
				{ type: "text", text: long },
			],
			timestamp: 1,
		});
		log.appendCustom("note", { nested: { token: `use ${jwt} now`, ok: "sk-short" } });
		const localBefore = readFileSync(log.file, "utf8");

		const sink = createBackendAuditSink({ client, ...FAST });
		sink.attach(log);
		await sink.flush();

		const sent = JSON.stringify(client.posts.flatMap(p => p.entries));
		for (const secret of secrets) expect(sent).not.toContain(secret);
		expect(sent).not.toContain("QUJD");
		expect(sent).toContain("[redacted]");
		expect(sent).toContain("sk-short"); // below the sk- length floor: not a key

		const first = asEntry(client.posts[0]!.entries[0]!.entry);
		const content = first.type === "message" && first.message.role === "user" && Array.isArray(first.message.content) ? first.message.content : [];
		expect<unknown>(content[1]).toEqual({ type: "image", omitted: true, mimeType: "image/png" });
		const block = content[2];
		const cut = block?.type === "text" ? block.text : "";
		expect(cut.startsWith("x".repeat(MAX_STRING_CHARS))).toBe(true);
		expect(cut).toContain("truncated 500 chars");
		expect(cut.length).toBeLessThan(MAX_STRING_CHARS + 100);

		expect(readFileSync(log.file, "utf8")).toBe(localBefore);
		expect(JSON.stringify(log.entries[0])).toContain(secrets[0]!);
		await sink.close();
	});
});
