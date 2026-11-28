import { describe, expect, it } from "bun:test";
import { writeFileSync } from "node:fs";
import { restoreSession, SessionLog, SessionLogError } from "../src/index.ts";
import { tempSessionFile } from "./fixtures.ts";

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
});
