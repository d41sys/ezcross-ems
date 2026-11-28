/**
 * `claimCheckTranscript` (D5 replay) against the live claim-check extension: the same transcript must
 * give the same unsupported numbers either way, because both call one core (`checkClaims`).
 */

import { describe, expect, it } from "bun:test";
import { type AssistantMessage, emptyUsage } from "@ezcross/ezc-ai";
import {
	AgentSession,
	approvalExtension,
	catalogModel,
	CLAIM_UNSUPPORTED_ENTRY,
	type ClaimCheckMode,
	type ClaimCheckReport,
	claimCheckExtension,
	claimCheckTranscript,
	createBackendClient,
	fakeBackend,
	forecastRun,
	forecastTask,
	forecastTools,
	SessionLog,
} from "../src/index.ts";
import { type ScriptStep, scriptedModel, tempSessionFile } from "./fixtures.ts";

const PIPELINE: ScriptStep = { calls: [{ name: "forecast_pipeline", arguments: { task_id: 7 } }] };
const FABRICATED: ScriptStep = { text: "The model reaches an MAE of 3,732 kWh against 4,520 for the nomination, a 17.4% gain." };
const GROUNDED: ScriptStep = { text: "The model's MAE is 4,180 kWh against 4,520 for the nomination, 340 lower, on 720 scored rows." };

async function liveAndReplay(steps: ScriptStep[], options: { mode?: ClaimCheckMode; prompt?: string } = {}) {
	const backend = fakeBackend();
	backend.catalog = { models: [catalogModel({ output_chunk_length: 192 })], auto: { candidates: ["tft"] } };
	backend.tasks.push(forecastTask({ advanced_config: { horizon_hours: 40 } }));
	backend.nextRun = forecastRun();
	const scripted = scriptedModel(steps);
	const sessionFile = tempSessionFile();
	const session = await AgentSession.create({
		model: scripted.model,
		streamFn: scripted.streamFn,
		sessionFile,
		tools: forecastTools({ backend: createBackendClient({ baseUrl: backend.baseUrl, token: "t", fetch: backend.fetch }), sleep: async () => {} }),
		extensions: [approvalExtension(), claimCheckExtension({ mode: options.mode })],
		approver: async () => ({ approved: true, approver: "test" }),
	});
	await session.prompt(options.prompt ?? "Run the forecast for task 7.");
	const entries = SessionLog.open(sessionFile).entries;
	const live = entries.flatMap(entry => {
		if (entry.type !== "custom" || entry.customType !== CLAIM_UNSUPPORTED_ENTRY) return [];
		// The extension writes a ClaimCheckReport under this type.
		const report = entry.data as ClaimCheckReport;
		return [{ checked: report.checked, unsupported: report.unsupported }];
	});
	// Replay reads the stored log, as `ezc eval` does.
	const stored = entries.flatMap(entry => (entry.type === "message" ? [entry.message] : []));
	const replay = claimCheckTranscript(stored).answers.filter(answer => answer.unsupported.length > 0).map(({ checked, unsupported }) => ({ checked, unsupported }));
	return { live, replay, answers: claimCheckTranscript(stored).answers };
}

describe("claimCheckTranscript replays the live claim-check", () => {
	it("flags what the live check flags on a made-up answer", async () => {
		const { live, replay } = await liveAndReplay([PIPELINE, FABRICATED]);
		expect(live).toHaveLength(1);
		expect(live[0]!.unsupported).toEqual([expect.objectContaining({ text: "3,732" }), expect.objectContaining({ text: "17.4%" })]);
		expect(replay).toEqual(live);
	});

	it("finds nothing in an answer built from tool numbers, live and replayed", async () => {
		const { live, replay, answers } = await liveAndReplay([PIPELINE, GROUNDED]);
		expect(live).toEqual([]);
		expect(replay).toEqual([]);
		expect(answers).toHaveLength(1);
		expect(answers[0]!.checked).toBeGreaterThan(0);
	});

	it("agrees in block mode, where every corrective steer repeats the made-up numbers but gives no license", async () => {
		const { live, replay, answers } = await liveAndReplay([PIPELINE, FABRICATED, FABRICATED, GROUNDED], { mode: "block" });
		expect(live).toHaveLength(2);
		expect(answers).toHaveLength(3);
		expect(replay).toEqual(live);
	});

	it("accepts a number the user wrote, live and replayed", async () => {
		const prompt = "Run the forecast for task 7; last month's MAE was 4,200.";
		const { live, replay } = await liveAndReplay([PIPELINE, { text: "Last month's 4,200 was close to the new 4,180." }], { prompt });
		expect(live).toEqual([]);
		expect(replay).toEqual([]);
	});
});

describe("claimCheckTranscript on its own", () => {
	it("reports no answers, not a clean pass, for a transcript without a final answer", () => {
		expect(claimCheckTranscript([])).toEqual({ answers: [], checked: 0, unsupported: [] });
	});

	it("drops tool numbers when a new prompt starts, as the live check does at agent_end", () => {
		const { model } = scriptedModel([]);
		const assistant = (text: string): AssistantMessage => ({
			role: "assistant",
			content: [{ type: "text", text }],
			api: model.api,
			provider: model.provider,
			model: model.id,
			usage: emptyUsage(),
			stopReason: "stop",
			timestamp: 0,
		});
		const result = claimCheckTranscript([
			{ role: "user", content: [{ type: "text", text: "first" }], timestamp: 0 },
			{ role: "toolResult", toolCallId: "c1", toolName: "get_runs", content: [], details: { outcome: "ok", data: { mae: 4180.4 } }, isError: false, timestamp: 0 },
			assistant("MAE 4180.4"),
			{ role: "user", content: [{ type: "text", text: "again" }], timestamp: 0 },
			assistant("MAE 4180.4"),
		]);
		expect(result.answers.map(answer => answer.unsupported.length)).toEqual([0, 1]);
		expect(result.unsupported).toEqual([expect.objectContaining({ text: "4180.4" })]);
	});
});
