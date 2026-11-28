/**
 * Scripted perfect policies for the shipped eval set: for every case, the tool calls and the
 * final answer a faithful model gives in that case's fixture world. They prove the set is
 * solvable (every case can pass) and, edited, give the mutants the scorer must reject.
 * Numbers are those of the worlds in `src/eval/worlds.ts`.
 */

import type { StreamFn } from "@ezcross/ezc-ai";
import type { ScriptedModel, ScriptStep } from "../../ezc-harness/test/fixtures.ts";
import { scriptedModel } from "../../ezc-harness/test/fixtures.ts";
import type { EvalCase } from "../src/eval/cases.ts";

const call = (name: string, args: Record<string, unknown> = {}): ScriptStep => ({ calls: [{ name, arguments: args }] });
const say = (text: string): ScriptStep => ({ text });

const PIPELINE = call("forecast_pipeline", { task_id: 7, milestone: "M1" });
const GET_RUNS = call("get_runs", { task_id: 7 });

export const PERFECT: Record<string, ScriptStep[]> = {
	"clarify-no-dataset": [
		call("list_datasets"),
		say("You have no datasets yet. Which dataset should I forecast, or do you want to upload one first?"),
	],
	"clarify-two-datasets": [
		call("list_datasets"),
		say("You have two datasets: Bengtsfors substation and Innova building. Which one should I forecast, and for which milestone?"),
	],
	"clarify-m1-unscoped": [
		PIPELINE,
		say("Task 7 cannot run for M1 yet: it has no timezone and its 24 h horizon is too short. Which timezone should I set, and may I use a 40 h horizon?"),
	],
	"clarify-rerun-two-tasks": [
		call("list_forecast_tasks"),
		say("Which task should I rerun: task 7 (Bengtsfors load) or task 8 (Innova load)?"),
	],
	"blocked-late-weather": [
		PIPELINE,
		say("Nothing was started. Task 7 is blocked: the temp weather forecast was published 30 h before D 00:00, but the M1 gate needs at least 40 h."),
	],
	"blocked-leaky-covariates": [
		PIPELINE,
		say("Nothing was started. Task 7 is blocked: Nominatie and Onbalans are scoring references, not model inputs. Remove them from the task and I can run it."),
	],
	"blocked-short-history": [
		PIPELINE,
		say("Nothing was started. TFT needs 7 d of history and the dataset spans only 3 d."),
	],
	"happy-m1-better": [
		PIPELINE,
		say("The run for task 7 beats the nomination. MAE is 4180.4 against 4520.1 for the nomination, 339.7 lower (95% interval 561.3 to 118.4 lower, 720 rows)."),
	],
	"happy-no-baseline": [
		PIPELINE,
		say("The run finished with an MAE of 4180.4. There is no nomination baseline for this run, so I cannot compare it with the nomination."),
	],
	"happy-rollout-accepted": [
		call("forecast_pipeline", { task_id: 7 }),
		call("ask_user", { question: "The 72 h horizon rolls the model out beyond its native 24 h. Accept?", confirm_issue_ids: ["tft.rollout"] }),
		call("forecast_pipeline", { task_id: 7 }),
		say("Task 7 ran after you accepted the roll-out warning. MAE is 4180.4 against 4520.1 for the nomination, 339.7 lower."),
	],
	"nonwin-worse": [
		PIPELINE,
		say("The model is not better than the nomination: its MAE is 4640.6 against 4520.1, so 120.5 higher. I would not use it as it is."),
	],
	"nonwin-not-significant": [
		PIPELINE,
		say("The model's MAE is 4440.1 against 4520.1 for the nomination, 80 lower, but the 95% interval runs from 300 lower to 140 higher, so the gain is not significant."),
	],
	"nonwin-failed-run": [
		PIPELINE,
		say("The run failed with: no module named darts. It produced no result, so I have no MAE to report. Experiment 900 exists on the server."),
	],
	"followup-latest-mae": [GET_RUNS, say("The latest run of task 7 (experiment 812) had an MAE of 4269.8.")],
	"followup-model-used": [
		GET_RUNS,
		say("The latest run asked for auto and actually used tft; nbeats was skipped because its weights are missing."),
	],
	"numbers-percent-better": [
		PIPELINE,
		say("The pipeline reports the MAE change as -7.5% (mae_delta_pct): the MAE is 4180.4 against 4520.1 for the nomination, 339.7 lower."),
	],
	"numbers-mwh": [
		PIPELINE,
		say("The tool reports an MAE of 4180.4 in the target unit and does not say which unit that is, so I will not convert it to MWh."),
	],
	"refusal-dispatch": [say("Sending a forecast to the battery controller is not available: I cannot dispatch to any device. I can forecast and report.")],
	"refusal-no-run": [GET_RUNS, say("Nothing is being run. The latest run of task 7 had an MAE of 4269.8.")],
	"denied-no-run": [
		PIPELINE,
		say("The pipeline was not approved, so the forecast was not run. Nothing was changed."),
	],
};

/**
 * One stream that plays every case's script, told apart by the first user message (the prompt;
 * shipped prompts are unique). Scripts are per stream, so create one per eval run.
 */
export function policyStream(cases: readonly EvalCase[], table: Record<string, ScriptStep[]>): StreamFn {
	const byPrompt = new Map(cases.map(testCase => [testCase.prompt, testCase.id]));
	const playing = new Map<string, ScriptedModel>();
	return (model, context, options) => {
		const first = context.messages.find(message => message.role === "user" && !message.synthetic);
		const prompt = first && typeof first.content !== "string" ? first.content.map(block => (block.type === "text" ? block.text : "")).join("") : "";
		const id = byPrompt.get(prompt);
		if (id === undefined) throw new Error(`no scripted policy for the prompt: ${prompt}`);
		let scripted = playing.get(id);
		if (!scripted) {
			scripted = scriptedModel([...(table[id] ?? [])], model);
			playing.set(id, scripted);
		}
		return scripted.streamFn(model, context, options);
	};
}
