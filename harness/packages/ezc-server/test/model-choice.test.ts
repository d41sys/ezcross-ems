import { describe, expect, it } from "bun:test";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { type AcpModelList, AssistantMessageEventStreamImpl, type StreamFn } from "@ezcross/ezc-ai";
import { AgentSession } from "@ezcross/ezc-harness";
import type { ClientFrame, HostFrame } from "@ezcross/ezc-wire";
import { ModelCatalog, ModelChoice } from "../src/model-choice.ts";
import { SessionHub } from "../src/session-hub.ts";
import { scriptedStream, tempDir, TEST_MODEL } from "./helpers.ts";

const LOW = { id: "low", name: "Low" };
const HIGH = { id: "high", name: "High" };
const LIST: AcpModelList = {
	models: [
		{ id: "big", name: "Big", levels: [LOW, HIGH] },
		{ id: "mid", name: "Mid", levels: [LOW, HIGH] },
		{ id: "small", name: "Small", levels: [] },
	],
	current: { id: "big", level: "low" },
};

const loaded = async (): Promise<ModelCatalog> => {
	const catalog = new ModelCatalog(async () => LIST, () => {});
	await catalog.load();
	return catalog;
};

describe("ModelChoice", () => {
	it("keeps the level when the next model has it, and drops it when not", async () => {
		const choice = new ModelChoice(await loaded(), join(tempDir(), "model.json"));
		expect(choice.current).toEqual({ id: "big", level: "low" });
		expect(choice.pick("big", "high")).toBe(true);
		expect(choice.pick("mid")).toBe(true);
		expect(choice.current).toEqual({ id: "mid", level: "high" });
		expect(choice.pick("small")).toBe(true);
		expect(choice.current).toEqual({ id: "small" });
	});

	it("refuses what the list does not have and keeps the pick", async () => {
		const choice = new ModelChoice(await loaded(), join(tempDir(), "model.json"));
		expect(choice.pick("gone")).toBe(false);
		expect(choice.pick("small", "low")).toBe(false);
		expect(choice.current).toEqual({ id: "big", level: "low" });
	});

	it("survives a restart, unless the model is gone or the file is broken", async () => {
		const file = join(tempDir(), "user", "model.json");
		new ModelChoice(await loaded(), file).pick("mid", "high");
		// Before the list is loaded the pick already counts.
		expect(new ModelChoice(new ModelCatalog(async () => LIST, () => {}), file).current).toEqual({ id: "mid", level: "high" });
		expect(new ModelChoice(await loaded(), file).current).toEqual({ id: "mid", level: "high" });
		writeFileSync(file, '{"id":"retired"}');
		expect(new ModelChoice(await loaded(), file).current).toEqual({ id: "big", level: "low" });
		writeFileSync(file, "{");
		expect(new ModelChoice(await loaded(), file).current).toEqual({ id: "big", level: "low" });
	});
});

describe("ModelCatalog", () => {
	it("loads once, and tries again after a failure", async () => {
		let calls = 0;
		let changes = 0;
		const catalog = new ModelCatalog(async () => {
			if (++calls === 1) throw new Error("offline");
			return LIST;
		}, () => changes++);
		await catalog.load();
		expect(catalog.list).toBeUndefined();
		await Promise.all([catalog.load(), catalog.load()]);
		await catalog.load();
		expect([calls, changes]).toEqual([2, 1]);
	});
});

describe("context usage", () => {
	it("tells every tab after an answer, and forgets it for another model or a new conversation", async () => {
		const script = scriptedStream([{ text: "one" }]);
		const streamFn: StreamFn = async (model, context, options) => {
			const message = await (await script(model, context, options)).result();
			const out = new AssistantMessageEventStreamImpl();
			const done = { ...message, model: model.id, usage: { ...message.usage, context: { used: 50, size: 200 } } };
			out.push({ type: "start", partial: { ...done, content: [] } });
			out.push({ type: "done", reason: "stop", message: done });
			return out;
		};
		const hub = new SessionHub({
			sessionDir: tempDir(),
			model: TEST_MODEL,
			streamFn,
			catalog: await loaded(),
			sessionFactory: ctx =>
				AgentSession.create({ model: ctx.model, streamFn: ctx.streamFn, tools: [], extensions: [], sessionFile: ctx.sessionFile, sessionId: ctx.sessionId }),
		});
		const user = await hub.getOrCreate({ userId: "1", email: "u@test.local", token: "t" });
		const states: Array<Extract<HostFrame, { t: "state" }>> = [];
		const { promise: told, resolve: tell } = Promise.withResolvers<unknown>();
		user.attach({
			id: "a",
			send: data => {
				const frame = JSON.parse(data) as HostFrame;
				if (frame.t !== "state") return;
				states.push(frame);
				tell(frame.state.contextUsage);
			},
		});
		expect(user.snapshotState().contextUsage).toBeUndefined();

		user.dispatch("a", { t: "prompt", text: "one" });
		expect(await told).toEqual({ tokens: 50, contextWindow: 200, percent: 25 });

		user.dispatch("a", { t: "set_model", id: "mid" });
		expect(states.at(-1)!.state.contextUsage).toBeUndefined();
		user.dispatch("a", { t: "set_model", id: "big" });
		expect(states.at(-1)!.state.contextUsage).toMatchObject({ tokens: 50 });

		// Refused while the run is still wrapping up.
		for (const { session } = user; user.session === session; await Bun.sleep(5)) user.dispatch("a", { t: "new_session" });
		expect(states.at(-1)!.state.contextUsage).toBeUndefined();
		hub.closeAll();
	});
});

describe("set_model frame", () => {
	it("applies from the next prompt, also while a run is active, and is told to every tab", async () => {
		const used: Array<[string, unknown]> = [];
		const hold = Promise.withResolvers<void>();
		const script = scriptedStream([{ text: "first answer", hold: hold.promise }, { text: "second" }]);
		const streamFn: StreamFn = (model, context, options) => {
			used.push([model.id, options?.reasoning]);
			return script(model, context, options);
		};
		const hub = new SessionHub({
			sessionDir: tempDir(),
			model: TEST_MODEL,
			streamFn,
			catalog: await loaded(),
			sessionFactory: ctx =>
				AgentSession.create({
					model: ctx.model,
					streamFn: ctx.streamFn,
					tools: [],
					extensions: [],
					sessionFile: ctx.sessionFile,
					sessionId: ctx.sessionId,
				}),
		});
		const user = await hub.getOrCreate({ userId: "1", email: "u@test.local", token: "t" });
		const frames: Record<string, HostFrame[]> = { a: [], b: [] };
		const { promise: idle, resolve: finished } = Promise.withResolvers<void>();
		const { promise: writing, resolve: started } = Promise.withResolvers<void>();
		let ends = 0;
		for (const id of ["a", "b"]) {
			user.attach({
				id,
				send: data => {
					const frame = JSON.parse(data) as HostFrame;
					frames[id]!.push(frame);
					if (id !== "a" || frame.t !== "event") return;
					if (frame.event.type === "message_update") started();
					if (frame.event.type === "agent_end" && ++ends === 2) finished();
				},
			});
		}
		const send = (frame: ClientFrame) => user.dispatch("a", frame);
		send({ t: "prompt", text: "one" });
		await writing;
		send({ t: "set_model", id: "mid", level: "high" });
		send({ t: "set_model", id: "gone" });
		send({ t: "prompt", text: "two" });
		hold.resolve();
		await idle;

		expect(used).toEqual([["big", "low"], ["mid", "high"]]);
		expect(frames.b!.find(frame => frame.t === "state")).toMatchObject({
			state: { model: { id: "mid", name: "Mid" }, thinkingLevel: "high", models: LIST.models },
		});
		expect(frames.a!.find(frame => frame.t === "error")).toMatchObject({ code: "model_unknown" });
		expect(frames.b!.some(frame => frame.t === "error")).toBe(false);
		hub.closeAll();
	});
});
