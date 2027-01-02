import { describe, expect, it } from "bun:test";
import { appendFileSync, writeFileSync } from "node:fs";
import { AgentSession, restoreSession, SessionLog, SessionLogError } from "../src/index.ts";
import { scriptedModel, tempSessionFile } from "./fixtures.ts";

describe("SessionLog", () => {
	it("appends entries and reloads them in order", () => {
		const file = tempSessionFile();
		const log = SessionLog.create(file, "abc");
		log.appendModelChange("anthropic", "m1");
		log.appendMessage({ role: "user", content: "hi", timestamp: 1 });
		log.appendCustom("note", { n: 1 });
		log.appendModelChange("anthropic", "m2");
		const reopened = SessionLog.open(file);
		expect(reopened.header).toMatchObject({ type: "session", id: "abc", version: 1 });
		expect(reopened.entries.map(e => e.type)).toEqual(["model_change", "message", "custom", "model_change"]);
		expect(restoreSession(reopened)).toEqual({
			sessionId: "abc",
			messages: [{ role: "user", content: "hi", timestamp: 1 }],
			modelId: "m2",
			provider: "anthropic",
		});
		const appended = reopened.appendCustom("later");
		expect(appended.parentId).toBe(reopened.entries.at(-2)!.id);
		expect(appended.id).toBe("abc:5");
	});

	it("refuses to overwrite and rejects malformed files", () => {
		const file = tempSessionFile();
		SessionLog.create(file, "x");
		expect(() => SessionLog.create(file, "y")).toThrow(SessionLogError);

		const empty = tempSessionFile();
		writeFileSync(empty, "");
		expect(() => SessionLog.open(empty)).toThrow("Empty session file");

		const noHeader = tempSessionFile();
		writeFileSync(noHeader, '{"type":"message"}\n');
		expect(() => SessionLog.open(noHeader)).toThrow("not a session header");

		const future = tempSessionFile();
		writeFileSync(future, '{"type":"session","version":9,"id":"z","timestamp":""}\n');
		expect(() => SessionLog.open(future)).toThrow("unsupported session version 9");

		const garbage = tempSessionFile();
		writeFileSync(garbage, '{"type":"session","version":1,"id":"z","timestamp":""}\nnot json\n');
		expect(() => SessionLog.open(garbage)).toThrow(":2: not valid JSON");
	});

	it("keeps what is written after a line that was cut off", () => {
		const file = tempSessionFile();
		SessionLog.create(file, "cut").appendMessage({ role: "user", content: "hi", timestamp: 1 });
		appendFileSync(file, '{"type":"message","id":"cut:2","mess');
		SessionLog.open(file, { recoverCorruptLines: true }).appendCustom("later");
		const again = SessionLog.open(file, { recoverCorruptLines: true });
		expect(again.entries.map(e => e.type)).toEqual(["message", "custom"]);
		expect(again.corruptLineCount).toBe(1);
	});

	it("a chat that was cut off while a tool ran goes on, with a result for each call", async () => {
		const first = scriptedModel([]);
		const file = tempSessionFile();
		const session = await AgentSession.create({ model: first.model, streamFn: first.streamFn, sessionFile: file, sessionId: "s" });
		await session.prompt("hi");
		const reply = session.messages.at(-1)!;
		if (reply.role !== "assistant") throw new Error("no reply");
		const log = SessionLog.open(file);
		const calls = ["a", "b"].map(id => ({ type: "toolCall" as const, id, name: "peek", arguments: {} }));
		log.appendMessage({ ...reply, content: calls, stopReason: "toolUse" });
		log.appendMessage({ role: "toolResult", toolCallId: "a", toolName: "peek", content: [{ type: "text", text: "1" }], isError: false, timestamp: 2 });
		// One whose call is on a line that could not be read.
		log.appendMessage({ role: "toolResult", toolCallId: "gone", toolName: "peek", content: [], isError: false, timestamp: 2 });
		appendFileSync(file, '{"type":"message"');

		for (const words of ["go on", "and again"]) {
			const next = scriptedModel([]);
			const resumed = await AgentSession.resume(file, { model: next.model, streamFn: next.streamFn });
			expect(await resumed.prompt(words)).toBe("completed");
			const sent = next.seen[0]!.messages;
			expect(sent.slice(0, 6).map(m => m.role)).toEqual(["user", "assistant", "assistant", "toolResult", "toolResult", "user"]);
			expect(sent[4]).toMatchObject({ toolCallId: "b", isError: true });
			expect(sent.at(-1)).toMatchObject({ role: "user", content: [{ text: words }] });
		}
	});
});
