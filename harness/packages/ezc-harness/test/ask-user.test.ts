/**
 * `ask_user` and the acknowledgements extension, end to end: scripted model, fake backend,
 * real session. A forecast task with a 72 h horizon raises one `confirm` pre-flight issue
 * (`tft.rollout`), which only the user may acknowledge.
 */

import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import {
	ACK_IGNORED_ENTRY,
	ACKNOWLEDGEMENT_ENTRY,
	acknowledgementsExtension,
	AgentSession,
	type AgentSessionEvent,
	type AuditSink,
	type ApprovalRequest,
	approvalExtension,
	type AskUserDetails,
	type Asker,
	createBackendClient,
	type EzcTool,
	forecastTools,
	type QuestionAnswer,
	type QuestionRequest,
	type SessionEntry,
	type FakeBackend,
	fakeBackend,
	forecastRun,
	forecastTask,
} from "../src/index.ts";
import { type ScriptedModel, type ScriptStep, scriptedModel, tempSessionFile } from "./fixtures.ts";

const RUN = (extra: Record<string, unknown> = {}) => ({ calls: [{ name: "run_forecast", arguments: { task_id: 7, ...extra } }] });
const ASK_CONFIRM = {
	calls: [
		{
			name: "ask_user",
			arguments: { question: "Accept the rollout issue?", options: [{ label: "Sure" }], confirm_issue_ids: ["tft.rollout"] },
		},
	],
};

interface World {
	backend: FakeBackend;
	tools: () => EzcTool[];
}

function customEntries(file: string, customType: string) {
	return readFileSync(file, "utf8")
		.trim()
		.split("\n")
		.slice(1)
		.map(line => JSON.parse(line) as SessionEntry)
		.filter(entry => entry.type === "custom" && entry.customType === customType);
}

function startedRuns(backend: FakeBackend): number {
	return backend.requests.filter(request => request.method === "POST" && request.path === "/forecast-tasks/7/run").length;
}

function world(): World {
	const backend = fakeBackend();
	backend.tasks.push(forecastTask({ advanced_config: { horizon_hours: 72 } }), forecastTask({ id: 8 }));
	backend.runs.push(forecastRun());
	const client = createBackendClient({ baseUrl: backend.baseUrl, token: "jwt-1", fetch: backend.fetch });
	return { backend, tools: () => forecastTools({ backend: client }) };
}

function sessionOptions(w: World, scripted: ScriptedModel, asker: Asker | undefined, approvals: ApprovalRequest[]) {
	return {
		model: scripted.model,
		streamFn: scripted.streamFn,
		tools: w.tools(),
		extensions: [acknowledgementsExtension(), approvalExtension()],
		approver: async (request: ApprovalRequest) => {
			approvals.push(request);
			return { approved: true, approver: "user:42" };
		},
		asker,
	};
}

async function start(steps: ScriptStep[], asker?: Asker) {
	const w = world();
	const scripted = scriptedModel(steps);
	const approvals: ApprovalRequest[] = [];
	const sessionFile = tempSessionFile();
	const session = await AgentSession.create({ ...sessionOptions(w, scripted, asker, approvals), sessionFile, sessionId: "s-1" });
	const events: AgentSessionEvent[] = [];
	session.subscribe(event => void events.push(event));
	return { ...w, scripted, approvals, session, sessionFile, events };
}

function answering(answer: QuestionAnswer, seen: QuestionRequest[] = []): Asker {
	return async request => {
		seen.push(request);
		return answer;
	};
}

function results(session: AgentSession, toolName: string) {
	return session.messages.flatMap(message => (message.role === "toolResult" && message.toolName === toolName ? [message] : []));
}

const text = (result: { content: Array<{ type: string; text?: string }> }) => result.content.map(block => block.text ?? "").join("");

describe("acknowledgements: only the user acknowledges confirm issues", () => {
	it("drops model-supplied `acknowledged` ids, logs them, and keeps the run blocked", async () => {
		const run = await start([RUN({ acknowledged: ["tft.rollout"] }), { text: "blocked" }]);
		await run.session.prompt("run it");

		expect(startedRuns(run.backend)).toBe(0);
		expect(JSON.parse(text(results(run.session, "run_forecast")[0]!))).toMatchObject({ outcome: "blocked", data: { issues: [{ id: "tft.rollout" }] } });
		// The approval card shows what would really run: no acknowledged ids.
		expect(run.approvals[0]!.input).toEqual({ task_id: 7 });
		expect(customEntries(run.sessionFile, ACK_IGNORED_ENTRY)).toEqual([
			expect.objectContaining({ data: { toolCallId: "call-1", toolName: "run_forecast", taskId: 7, dropped: ["tft.rollout"] } }),
		]);
	});

	it("an Accept stores the ids for the task and they replace `acknowledged` on the next run", async () => {
		const seen: QuestionRequest[] = [];
		const run = await start(
			[RUN(), ASK_CONFIRM, RUN({ acknowledged: ["not-accepted"] }), { text: "started" }],
			answering({ selected: "Accept", answeredBy: "user:42" }, seen),
		);
		await run.session.prompt("run it");

		// The model's own options are ignored; the issue texts come from the last pre-flight.
		expect(seen).toEqual([
			{
				toolCallId: "call-2",
				question: "Accept the rollout issue?",
				options: [{ label: "Accept" }, { label: "Don't accept" }],
				confirmIssues: [{ id: "tft.rollout", message: expect.stringContaining("72 h horizon") }],
			},
		]);
		const [asked] = results(run.session, "ask_user");
		expect(text(asked!)).toBe("Accept");
		expect(asked!.details).toMatchObject({ selected: "Accept", accepted: true, confirm_issue_ids: ["tft.rollout"], answered_by: "user:42" });

		expect(startedRuns(run.backend)).toBe(1);
		expect(run.approvals.map(request => request.input)).toEqual([{ task_id: 7 }, { task_id: 7, acknowledged: ["tft.rollout"] }]);
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY)).toEqual([
			expect.objectContaining({ data: { taskId: 7, issueIds: ["tft.rollout"], question: "Accept the rollout issue?", acceptedBy: "user:42" } }),
		]);
		expect(customEntries(run.sessionFile, ACK_IGNORED_ENTRY)).toEqual([
			expect.objectContaining({ data: expect.objectContaining({ taskId: 7, dropped: ["not-accepted"] }) }),
		]);
	});

	it("Don't accept keeps the block, even when the model then passes the id itself", async () => {
		const run = await start(
			[RUN(), ASK_CONFIRM, RUN({ acknowledged: ["tft.rollout"] }), { text: "still blocked" }],
			answering({ selected: "Don't accept", answeredBy: "user:42" }),
		);
		await run.session.prompt("run it");

		const [asked] = results(run.session, "ask_user");
		expect(text(asked!)).toBe("Don't accept");
		expect((asked!.details as AskUserDetails).accepted).toBe(false);
		expect(startedRuns(run.backend)).toBe(0);
		expect(results(run.session, "run_forecast").map(result => JSON.parse(text(result)).outcome)).toEqual(["blocked", "blocked"]);
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY)).toEqual([]);
	});

	it("a typed answer to a confirm question is not an Accept", async () => {
		const run = await start(
			[RUN(), ASK_CONFIRM, RUN(), { text: "blocked" }],
			answering({ custom: "  Accept, I guess  ", answeredBy: "user:42" }),
		);
		await run.session.prompt("run it");

		const [asked] = results(run.session, "ask_user");
		expect(text(asked!)).toBe("Accept, I guess");
		expect(asked!.details).toMatchObject({ selected: null, custom: "Accept, I guess", accepted: false });
		expect(startedRuns(run.backend)).toBe(0);
	});

	it("refuses confirm ids that the last pre-flight did not leave open", async () => {
		const ask = (ids: string[]) => ({ calls: [{ name: "ask_user", arguments: { question: "Accept?", confirm_issue_ids: ids } }] });
		const run = await start([ask(["tft.rollout"]), RUN(), ask(["made.up"]), { text: "ok" }], answering({ selected: "Accept" }));
		await run.session.prompt("run it");

		const [noPreflight, unknownId] = results(run.session, "ask_user");
		expect(noPreflight!.isError).toBe(true);
		expect(text(noPreflight!)).toContain("No confirm issue is open");
		expect(unknownId!.isError).toBe(true);
		expect(text(unknownId!)).toContain("not open confirm issues: made.up. Open confirm issues: tft.rollout.");
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY)).toEqual([]);
	});

	it("an acceptance does not survive a change to its task: the next pre-flight blocks again", async () => {
		const pipeline = { calls: [{ name: "forecast_pipeline", arguments: { task_id: 7, acknowledged: ["tft.rollout"] } }] };
		const update = { calls: [{ name: "update_forecast_task", arguments: { task_id: 7, horizon_hours: 96 } }] };
		const run = await start([RUN(), ASK_CONFIRM, update, pipeline, { text: "blocked again" }], answering({ selected: "Accept", answeredBy: "user:42" }));
		await run.session.prompt("run it");

		const [updated] = results(run.session, "update_forecast_task");
		expect(JSON.parse(text(updated!))).toMatchObject({ outcome: "ok" });
		const [piped] = results(run.session, "forecast_pipeline");
		expect(JSON.parse(text(piped!))).toMatchObject({ outcome: "blocked", data: { issues: [{ id: "tft.rollout" }] } });
		expect(startedRuns(run.backend)).toBe(0);
		expect(run.approvals.at(-1)!.input).toEqual({ task_id: 7 });
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY).map(entry => entry.type === "custom" && entry.data)).toEqual([
			{ taskId: 7, issueIds: ["tft.rollout"], question: "Accept the rollout issue?", acceptedBy: "user:42" },
			{ taskId: 7, reset: true, toolName: "update_forecast_task" },
		]);
	});

	it("a site or timezone update resets the acceptance as well", async () => {
		const pipeline = { calls: [{ name: "forecast_pipeline", arguments: { task_id: 7, acknowledged: ["tft.rollout"] } }] };
		const update = { calls: [{ name: "update_forecast_task", arguments: { task_id: 7, latitude: 52.37, longitude: 4.89, timezone: "Europe/Amsterdam" } }] };
		const run = await start([RUN(), ASK_CONFIRM, update, pipeline, { text: "blocked again" }], answering({ selected: "Accept", answeredBy: "user:42" }));
		await run.session.prompt("run it");
		const [piped] = results(run.session, "forecast_pipeline");
		expect(JSON.parse(text(piped!))).toMatchObject({ outcome: "blocked", data: { issues: [{ id: "tft.rollout" }] } });
		expect(startedRuns(run.backend)).toBe(0);
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY).map(entry => entry.type === "custom" && entry.data)).toContainEqual({
			taskId: 7,
			reset: true,
			toolName: "update_forecast_task",
		});
	});

	it("a change to another task keeps the acceptance", async () => {
		const update = (taskId: number) => ({ calls: [{ name: "update_forecast_task", arguments: { task_id: taskId, horizon_hours: 96 } }] });
		const run = await start([RUN(), ASK_CONFIRM, update(8), RUN(), { text: "ok" }], answering({ selected: "Accept" }));
		await run.session.prompt("run it");
		expect(startedRuns(run.backend)).toBe(1);
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY)).toHaveLength(1);
	});

	it("acknowledgement entries reach the audit sink like every other entry", async () => {
		const mirrored: SessionEntry[] = [];
		const sink: AuditSink = {
			attach: log => void log.onAppend(entry => void mirrored.push(entry)),
			flush: async () => {},
			status: () => ({ state: "ok", pending: 0, skipped: 0 }),
			subscribe: () => () => {},
			close: async () => {},
		};
		const w = world();
		const scripted = scriptedModel([RUN(), ASK_CONFIRM, { calls: [{ name: "update_forecast_task", arguments: { task_id: 7, horizon_hours: 96 } }] }, { text: "done" }]);
		const session = await AgentSession.create({
			...sessionOptions(w, scripted, answering({ selected: "Accept", answeredBy: "user:42" }), []),
			sessionFile: tempSessionFile(),
			sessionId: "s-audit",
			auditSink: sink,
		});
		await session.prompt("run it");

		const acknowledgements = mirrored.flatMap(entry => (entry.type === "custom" && entry.customType === ACKNOWLEDGEMENT_ENTRY ? [entry.data] : []));
		expect(acknowledgements).toEqual([
			{ taskId: 7, issueIds: ["tft.rollout"], question: "Accept the rollout issue?", acceptedBy: "user:42" },
			{ taskId: 7, reset: true, toolName: "update_forecast_task" },
		]);
	});
});

describe("acknowledgements survive a resume", () => {
	it("accepted ids are restored from the log, so the next run starts", async () => {
		const first = await start([RUN(), ASK_CONFIRM, { text: "accepted" }], answering({ selected: "Accept", answeredBy: "user:42" }));
		await first.session.prompt("run it");
		expect(startedRuns(first.backend)).toBe(0);

		const next = scriptedModel([RUN(), { text: "started" }]);
		const approvals: ApprovalRequest[] = [];
		const resumed = await AgentSession.resume(first.sessionFile, sessionOptions(first, next, undefined, approvals));
		await resumed.prompt("go on");

		expect(startedRuns(first.backend)).toBe(1);
		expect(approvals.map(request => request.input)).toEqual([{ task_id: 7, acknowledged: ["tft.rollout"] }]);
	});

	it("a cleared acceptance stays cleared after a resume", async () => {
		const update = { calls: [{ name: "update_forecast_task", arguments: { task_id: 7, horizon_hours: 96 } }] };
		const first = await start([RUN(), ASK_CONFIRM, update, { text: "accepted, then changed" }], answering({ selected: "Accept" }));
		await first.session.prompt("run it");

		const next = scriptedModel([RUN(), { text: "blocked" }]);
		const resumed = await AgentSession.resume(first.sessionFile, sessionOptions(first, next, undefined, []));
		await resumed.prompt("go on");
		expect(startedRuns(first.backend)).toBe(0);
	});

	it("the last blocked pre-flight is restored too, so a question can name its issues", async () => {
		const first = await start([RUN(), { text: "blocked, will ask" }]);
		await first.session.prompt("run it");

		const seen: QuestionRequest[] = [];
		const next = scriptedModel([ASK_CONFIRM, RUN(), { text: "started" }]);
		const asker = answering({ selected: "Accept", answeredBy: "user:42" }, seen);
		const resumed = await AgentSession.resume(first.sessionFile, sessionOptions(first, next, asker, []));
		await resumed.prompt("ask me");

		expect(seen[0]!.confirmIssues).toEqual([{ id: "tft.rollout", message: expect.stringContaining("72 h horizon") }]);
		expect(startedRuns(first.backend)).toBe(1);
	});
});

describe("ask_user", () => {
	it("returns the chosen label as text, with the question, options and recommended index passed to the host", async () => {
		const seen: QuestionRequest[] = [];
		const options = [{ label: "TiDE", description: "native 96 h" }, { label: "auto" }];
		const run = await start(
			[{ calls: [{ name: "ask_user", arguments: { question: "Which model?", options, recommended: 1 } }] }, { text: "ok" }],
			answering({ selected: "TiDE", answeredBy: "user:42" }, seen),
		);
		await run.session.prompt("pick");

		expect(seen).toEqual([{ toolCallId: "call-1", question: "Which model?", options, recommended: 1 }]);
		const [asked] = results(run.session, "ask_user");
		expect(text(asked!)).toBe("TiDE");
		expect(asked!.isError).toBe(false);
		expect(asked!.details).toEqual({ question: "Which model?", options, selected: "TiDE", answered_by: "user:42" });
	});

	it("a typed answer with no options is returned as typed", async () => {
		const run = await start(
			[{ calls: [{ name: "ask_user", arguments: { question: "Which site?" } }] }, { text: "ok" }],
			answering({ custom: "the one in Bengtsfors" }),
		);
		await run.session.prompt("site");
		const [asked] = results(run.session, "ask_user");
		expect(text(asked!)).toBe("the one in Bengtsfors");
		expect(asked!.details).toMatchObject({ options: [], selected: null, custom: "the one in Bengtsfors" });
	});

	it("an answer that matches no offered option is rejected, not guessed", async () => {
		const run = await start(
			[{ calls: [{ name: "ask_user", arguments: { question: "Which model?", options: [{ label: "TiDE" }] } }] }, { text: "ok" }],
			answering({ selected: "TFT" }),
		);
		await run.session.prompt("pick");
		const [asked] = results(run.session, "ask_user");
		expect(asked!.isError).toBe(true);
		expect(text(asked!)).toContain("did not match any offered option");
	});

	it("duplicate option labels are an error and nothing is asked", async () => {
		const seen: QuestionRequest[] = [];
		const run = await start(
			[{ calls: [{ name: "ask_user", arguments: { question: "Which?", options: [{ label: "a" }, { label: " a " }] } }] }, { text: "ok" }],
			answering({ selected: "a" }, seen),
		);
		await run.session.prompt("pick");
		expect(seen).toEqual([]);
		expect(text(results(run.session, "ask_user")[0]!)).toContain("option labels must be unique");
	});
});

describe("cancelling a question", () => {
	it("Stop while the user is being asked resolves the question as cancelled and the run ends", async () => {
		const { promise: asking, resolve: reached } = Promise.withResolvers<void>();
		// An asker that never answers and ignores the signal: Stop must still not wait on it.
		const run = await start([RUN(), ASK_CONFIRM, { text: "never reached" }], () => {
			reached();
			return new Promise<QuestionAnswer>(() => {});
		});
		const done = run.session.prompt("run it");
		await asking;
		run.session.abort();

		// A hang here fails the test on bun's own 5 s timeout.
		expect(await done).toBe("aborted");
		expect(run.events.filter(event => event.type === "question_requested")).toHaveLength(1);
		expect(run.events.find(event => event.type === "question_resolved")).toMatchObject({ toolCallId: "call-2", cancelled: true });
		expect(customEntries(run.sessionFile, ACKNOWLEDGEMENT_ENTRY)).toEqual([]);
		expect(startedRuns(run.backend)).toBe(0);
	});

	it("a session with no asker (headless) resolves every question as cancelled", async () => {
		const run = await start([RUN(), ASK_CONFIRM, RUN(), { text: "blocked" }]);
		await run.session.prompt("run it");

		const [asked] = results(run.session, "ask_user");
		expect(text(asked!)).toContain("did not answer (cancelled)");
		expect(asked!.isError).toBe(false);
		expect(asked!.details).toMatchObject({ selected: null, accepted: false, cancelled: true });
		expect(startedRuns(run.backend)).toBe(0);
		expect(run.events.find(event => event.type === "question_resolved")).toMatchObject({ cancelled: true });
	});

	it("an asker that throws cancels the question instead of failing the run", async () => {
		const run = await start([{ calls: [{ name: "ask_user", arguments: { question: "Which model?" } }] }, { text: "ok" }], async () => {
			throw new Error("socket closed");
		});
		expect(await run.session.prompt("pick")).toBe("completed");
		expect(results(run.session, "ask_user")[0]!.details).toMatchObject({ cancelled: true });
	});
});
