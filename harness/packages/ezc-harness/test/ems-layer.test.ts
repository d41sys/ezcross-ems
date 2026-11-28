import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import { Type } from "@sinclair/typebox";
import {
	AgentSession,
	approvalExtension,
	type Approver,
	CLAIM_UNRESOLVED_ENTRY,
	CLAIM_UNSUPPORTED_ENTRY,
	type ClaimCheckOptions,
	claimCheckExtension,
	APPROVAL_ENTRY,
	createBackendClient,
	defineTool,
	DEFAULT_FORBIDDEN_INPUTS,
	type EzcTool,
	type ExtensionFactory,
	findActionClaims,
	forecastTools,
	type ForecastRun,
	type ForecastToolDeps,
	type ForecastTask,
	MILESTONES,
	preflight,
	SHORT_CIRCUIT_STEER_ENTRY,
	SHORT_CIRCUIT_VIOLATION_ENTRY,
	type SessionEntry,
	shortCircuitExtension,
	type ToolEnvelope,
	catalogModel,
	fakeBackend,
	forecastRun,
	forecastTask,
	PROFILE,
} from "../src/index.ts";
import { type ScriptStep, scriptedModel, tempSessionFile } from "./fixtures.ts";

const ids = (issues: { id: string; severity: string }[]) => issues.map(issue => `${issue.severity}:${issue.id}`);
// 192 steps of 15 min = 48 h native horizon, so a 40 h horizon needs no roll-out confirmation.
const longCatalog = () => ({ models: [catalogModel({ output_chunk_length: 192 })], auto: { candidates: ["tft"] } });
const catalog = longCatalog();
const check = (task: ForecastTask, extra: Partial<Parameters<typeof preflight>[0]> = {}) =>
	preflight({ task, profile: PROFILE, catalog, ...extra });

/** A task that follows the M1 protocol: 40 h horizon, weather forecast published 48 h ahead, issued on the Amsterdam clock. */
function m1Task(overrides: Record<string, unknown> = {}, covariates: string[] = ["temp"]): ForecastTask {
	return forecastTask({
		selected_covariates: covariates,
		advanced_config: {
			horizon_hours: 40,
			timezone: "Europe/Amsterdam",
			data_timezone: "UTC",
			milestone: "M1",
			issued_covariates: { temp: { column: "temp_icon_d2", lead_hours: 48 } },
			...overrides,
		},
	});
}

describe("preflight: site, history, forbidden inputs", () => {
	it("blocks a missing or impossible site instead of letting the backend default to Eindhoven", () => {
		for (const bad of [{ latitude: null }, { longitude: "4.89" }, { latitude: 91 }, { longitude: -181 }, { latitude: Number.NaN }]) {
			const task = forecastTask({ advanced_config: bad });
			expect(check(task)).toEqual([expect.objectContaining({ id: "site_missing", severity: "block", source: "task.advanced_config.latitude/longitude" })]);
		}
	});

	it("blocks when the data covers less time than the model's lookback, using the explicit lookback_days of a chosen model", () => {
		const short = { ...PROFILE, time_coverage: { ...PROFILE.time_coverage, span_hours: 72 } };
		expect(ids(preflight({ task: forecastTask(), profile: short, catalog }))).toEqual(["block:tft.history"]);
		const tenDays = { ...PROFILE, time_coverage: { ...PROFILE.time_coverage, span_hours: 240 } };
		expect(check(forecastTask(), { profile: tenDays })).toEqual([]);
		const longer = forecastTask({ advanced_config: { lookback_days: 14 } });
		const issue = preflight({ task: longer, profile: tenDays, catalog })[0]!;
		expect(issue).toMatchObject({ id: "tft.history", severity: "block", source: "profile.time_coverage.span_hours vs model-catalog.lookback" });
		expect(issue.message).toContain("14 d");
	});

	it("in auto mode a model with too little history is dropped, and the run is blocked only when none is left", () => {
		const short = { ...PROFILE, time_coverage: { ...PROFILE.time_coverage, span_hours: 72 } };
		const roomy = catalogModel({ id: "small", name: "Small", lookback: { default_days: 2, min_days: 1, max_days: 5, editable: true } });
		const both = { models: [catalogModel(), roomy], auto: { candidates: ["tft", "small"] } };
		expect(ids(preflight({ task: forecastTask({ model_id: "auto" }), profile: short, catalog: both }))).toEqual(["info:tft.history"]);
		expect(ids(preflight({ task: forecastTask({ model_id: "auto" }), profile: short, catalog }))).toEqual(["info:tft.history", "block:auto_empty"]);
	});

	it("blocks nominatie/onbalans covariates case-insensitively, and the forecast column behind an issued covariate", () => {
		const task = forecastTask({
			selected_covariates: ["temp", "NOMINATIE [kWh]", "Onbalans Vol [kWh]", "ghi"],
			advanced_config: { issued_covariates: { temp: { column: "nominatie_copy", lead_hours: 48 } } },
		});
		const found = check(task).filter(issue => issue.id.startsWith("forbidden_input"));
		expect(found.map(issue => [issue.id, issue.severity, issue.source])).toEqual([
			["forbidden_input.NOMINATIE [kWh]", "block", "task.selected_covariates"],
			["forbidden_input.Onbalans Vol [kWh]", "block", "task.selected_covariates"],
			["forbidden_input.nominatie_copy", "block", "task.advanced_config.issued_covariates.temp.column"],
		]);
		expect(found[0]!.message).toContain("'nominatie'");
	});

	it("uses the configured forbidden list instead of the default one", () => {
		const task = forecastTask({ selected_covariates: ["Spot_price", "nominatie_kwh"] });
		expect(DEFAULT_FORBIDDEN_INPUTS).toContain("onbalans");
		expect(ids(check(task, { config: { forbiddenInputs: ["spot"] } }))).toEqual(["block:forbidden_input.Spot_price"]);
	});
});

describe("preflight: milestone validity", () => {
	it("passes a task that issues 40 h ahead of D 00:00 with weather published 48 h before it is valid", () => {
		expect(check(m1Task())).toEqual([]);
	});

	it("blocks weather published after the gate: M1 needs lead >= 40 h, M3 only 25 h", () => {
		const late = { issued_covariates: { temp: { column: "temp_ecmwf_00z", lead_hours: 30 } } };
		const issue = check(m1Task(late))[0]!;
		expect(issue).toMatchObject({ id: "milestone.temp.issued_late", severity: "block", source: "task.advanced_config.issued_covariates.temp.lead_hours" });
		expect(issue.message).toContain("30 h");
		expect(issue.message).toContain("at least 40 h");
		expect(check(m1Task({ ...late, horizon_hours: 25, milestone: "M3" }))).toEqual([]);
	});

	it("blocks a covariate fed as observed values, but not the calendar ones the engine computes", () => {
		const bare = m1Task({ issued_covariates: undefined }, ["temp", "hour", "solar_elevation"]);
		expect(ids(check(bare))).toEqual(["block:milestone.temp.not_issued"]);
	});

	it("blocks an issue time after the gate and asks about one well before it", () => {
		expect(ids(check(m1Task({ horizon_hours: 24 })))).toEqual(["block:milestone.issue_after_gate"]);
		expect(ids(check(m1Task({ horizon_hours: 48 })))).toEqual(["confirm:milestone.issue_before_gate"]);
		expect(ids(check(m1Task({ horizon_hours: 24, milestone: "M3" })))).toEqual([]);
	});

	it("takes the milestone from the argument over the task, applies no rules without one, and rejects unknown ones", () => {
		const task = m1Task({ horizon_hours: 24 });
		expect(ids(check(task, { milestone: "M3" }))).toEqual([]);
		expect(ids(check(forecastTask({ selected_covariates: ["temp"] })))).toEqual([]);
		expect(check(task, { milestone: "M9" })[0]).toMatchObject({ id: "milestone_unknown", severity: "block" });
		const custom = { M9: { id: "M9", gate: "06:00 on D-1", gateLeadHours: 18 } };
		expect(ids(check(m1Task({ horizon_hours: 43 }), { milestone: "M9", config: { milestones: custom } }))).toEqual([]);
		expect(MILESTONES.M1.gateLeadHours).toBe(15);
	});

	it("blocks an M1 run without a valid IANA timezone: the gate is a local clock time", () => {
		for (const timezone of [undefined, "", "+01:00", "Mars/Olympus", 1]) {
			const issues = check(m1Task({ timezone }));
			expect(issues).toEqual([expect.objectContaining({ id: "milestone.timezone_missing", severity: "block", source: "task.advanced_config.timezone" })]);
		}
		expect(check(m1Task({ timezone: undefined }))[0]!.message).toContain("M1 gate (09:00 on D-1)");
		// Not an M1 rule only: every milestone gate is a local time; without a milestone nothing applies.
		expect(ids(check(m1Task({ timezone: undefined, horizon_hours: 25, milestone: "M3" })))).toEqual(["block:milestone.timezone_missing"]);
		expect(ids(check(forecastTask({ selected_covariates: ["temp"] })))).toEqual([]);
	});

	it("blocks naive timestamps without data_timezone, but not timestamps that carry an offset", () => {
		// The backend normalises start/end to UTC, so a naive CSV is profiled with start '...+00:00': tz_aware decides.
		const coverage = { ...PROFILE.time_coverage, start: "2024-03-31T02:00:00+00:00" };
		const naive = { ...PROFILE, time_coverage: { ...coverage, tz_aware: false } };
		const offset = { ...PROFILE, time_coverage: { ...coverage, tz_aware: true } };
		const withoutZone = m1Task({ data_timezone: undefined });

		const [issue] = check(withoutZone, { profile: naive });
		expect(issue).toMatchObject({ id: "milestone.data_timezone_missing", severity: "block", source: "task.advanced_config.data_timezone vs profile.time_coverage.tz_aware" });
		expect(ids(check(m1Task({ data_timezone: "UTC+1" }), { profile: naive }))).toEqual(["block:milestone.data_timezone_missing"]);
		expect(check(m1Task(), { profile: naive })).toEqual([]);
		expect(check(withoutZone, { profile: offset })).toEqual([]);
		expect(check(withoutZone)).toEqual([]); // PROFILE is tz-aware
		// Without the site zone only that is reported: the data's clock is moot until the site's is known.
		expect(ids(check(m1Task({ timezone: undefined, data_timezone: undefined }), { profile: naive }))).toEqual(["block:milestone.timezone_missing"]);
	});

	it("falls back to the start string's offset for profiles stored before tz_aware existed", () => {
		const legacy = (start: string) => {
			const { tz_aware: _drop, ...coverage } = PROFILE.time_coverage;
			return { ...PROFILE, time_coverage: { ...coverage, start } };
		};
		const withoutZone = m1Task({ data_timezone: undefined });

		const [issue] = check(withoutZone, { profile: legacy("2024-03-31T02:00:00") });
		expect(issue).toMatchObject({ id: "milestone.data_timezone_missing", severity: "block", source: "task.advanced_config.data_timezone vs profile.time_coverage.start" });
		expect(issue!.message).toContain("2024-03-31T02:00:00");
		expect(check(withoutZone, { profile: legacy("2024-03-31T03:00:00+02:00") })).toEqual([]);
		// A legacy profile of a naive CSV carries '+00:00', indistinguishable from an aware one: not blocked here.
		expect(check(withoutZone, { profile: legacy("2024-03-31T02:00:00+00:00") })).toEqual([]);
	});
});

describe("preflight: baseline", () => {
	it("asks for confirmation when the target is the nomination, and says so when the dataset has none", () => {
		const nomination = forecastTask({ target_column: "Nominatie [kWh]" });
		expect(check(nomination)).toEqual([expect.objectContaining({ id: "no_baseline", severity: "confirm", source: "task.target_column" })]);
		const without = { ...PROFILE, numeric_columns: ["load_kw", "temp"] };
		expect(check(forecastTask(), { profile: without })).toEqual([expect.objectContaining({ id: "no_baseline", severity: "info" })]);
		const withNomination = { ...PROFILE, numeric_columns: ["load_kw", "Nominatie [kWh]"] };
		expect(check(forecastTask(), { profile: withNomination })).toEqual([]);
	});
});

function pipelineSetup(options: { now?: () => number; sleep?: (ms: number, signal?: AbortSignal) => Promise<void>; maxWait?: number; queuedWait?: number } = {}) {
	const backend = fakeBackend();
	backend.catalog = longCatalog();
	const tools = forecastTools({
		backend: createBackendClient({ baseUrl: backend.baseUrl, token: "t", fetch: (input, init) => backend.fetch(input, init) }),
		pollMs: 1000,
		sleep: options.sleep ?? (async () => {}),
		now: options.now,
		pipelineMaxWaitMs: options.maxWait,
		pipelineQueuedTimeoutMs: options.queuedWait,
	});
	const pipeline = tools.find(tool => tool.name === "forecast_pipeline")!;
	const run = async (params: Record<string, unknown>, signal?: AbortSignal) =>
		(await pipeline.execute("c1", params as never, signal)).details as ToolEnvelope<Record<string, unknown>>;
	return { backend, run, pipeline, tools, paths: () => backend.requests.map(request => `${request.method} ${request.path.split("?")[0]}`) };
}

describe("forecast_pipeline", () => {
	it("is one simulate-level tool, so a single approval covers preflight, run, wait and post-check", () => {
		const { pipeline } = pipelineSetup();
		expect([pipeline.level, pipeline.replay]).toEqual(["simulate", "never"]);
	});

	it("refuses with blocked + issues and never starts a run while a block issue is open", async () => {
		const { backend, run, paths } = pipelineSetup();
		backend.tasks.push(m1Task({ issued_covariates: { temp: { column: "temp_ecmwf_00z", lead_hours: 30 } } }));
		const result = await run({ task_id: 7 });
		expect(result.outcome).toBe("blocked");
		expect(result.data).toMatchObject({ stage: "preflight", issues: [{ id: "milestone.temp.issued_late" }] });
		expect(paths().some(path => path === "POST /forecast-tasks/7/run")).toBe(false);
	});

	it("starts the run once confirm issues are acknowledged, not before", async () => {
		const { backend, run } = pipelineSetup();
		backend.tasks.push(forecastTask({ advanced_config: { horizon_hours: 72 } }));
		backend.runs.push(forecastRun());
		expect((await run({ task_id: 7 })).outcome).toBe("blocked");
		const done = await run({ task_id: 7, acknowledged: ["tft.rollout"] });
		expect(done.outcome).toBe("ok");
	});

	it("waits through queued and running, then reports numbers with units when the model beats the nomination", async () => {
		const states = ["queued", "running", "running"];
		let polls = 0;
		const { backend, run, paths } = pipelineSetup({
			sleep: async () => {
				polls += 1;
			},
		});
		backend.tasks.push(m1Task());
		const live = forecastRun({ status: "queued" });
		backend.runs.push(live);
		const original = backend.fetch;
		backend.fetch = async (input, init) => {
			if (input.endsWith("/runs")) live.status = states.shift() ?? "completed";
			return original(input, init);
		};
		const result = await run({ task_id: 7, milestone: "M1" });
		expect(result.outcome).toBe("ok");
		expect(result.data).toMatchObject({
			verdict: "better",
			experiment_id: 900,
			model_used: "tft",
			baseline_column: "Nominatie [kWh]",
			scored_rows: 720,
			model_mae: 4180.4,
			baseline_mae: 4520.1,
			mae_delta: -339.7,
			mae_delta_ci95_low: -561.3,
			mae_delta_ci95_high: -118.4,
			significant: true,
			issue_lead_hours: 15,
		});
		expect(result.units).toMatchObject({ model_mae: "target unit", scored_rows: "rows", horizon_hours: "h" });
		expect(polls).toBe(3);
		expect(paths().filter(path => path === "POST /forecast-tasks/7/run")).toHaveLength(1);
	});

	it("is not_better_than_baseline when the model loses or the gain is within noise, and ok with no baseline", async () => {
		const outcomes: Array<[Partial<ForecastRun>, string, string]> = [
			[{ baseline: { ...forecastRun().baseline!, mae_delta: 120.5, mae_delta_ci95: [40, 200], significant: true } }, "not_better_than_baseline", "worse"],
			[{ baseline: { ...forecastRun().baseline!, mae_delta: -80, mae_delta_ci95: [-300, 140], significant: false } }, "not_better_than_baseline", "not_significant"],
			[{ baseline: null }, "ok", "no_baseline"],
		];
		for (const [patch, outcome, verdict] of outcomes) {
			const { backend, run } = pipelineSetup();
			backend.tasks.push(forecastTask());
			backend.runs.push(forecastRun(patch));
			const result = await run({ task_id: 7 });
			expect([result.outcome, result.data.verdict]).toEqual([outcome, verdict]);
		}
	});

	it("passes the backend's own failure through: failed run, rejected request", async () => {
		const failing = pipelineSetup();
		failing.backend.tasks.push(forecastTask());
		failing.backend.runs.push(forecastRun({ status: "failed", error_message: "no module named darts", metrics: null, baseline: null }));
		expect(await failing.run({ task_id: 7 })).toMatchObject({ outcome: "failed", data: { stage: "run", error: "no module named darts", action_taken: true } });
		const missing = pipelineSetup();
		expect(await missing.run({ task_id: 404 })).toMatchObject({ outcome: "infeasible", data: { status: 404 } });
	});

	it("stops waiting after the bounded time and says the run is still on the server", async () => {
		let clock = 0;
		let polls = 0;
		const { backend, run } = pipelineSetup({
			now: () => clock,
			sleep: async ms => {
				clock += ms;
				polls += 1;
			},
			maxWait: 5000,
		});
		backend.tasks.push(forecastTask());
		backend.runs.push(forecastRun({ status: "running", metrics: null, baseline: null }));
		const result = await run({ task_id: 7 });
		expect(result).toMatchObject({ outcome: "failed", data: { stage: "wait", reason: "timeout", action_taken: true, experiment_id: 900, status: "running" } });
		expect(polls).toBe(5);
		expect(result.hint).toContain("get_runs");
	});

	it("reports a missing worker when the run stays queued, well before the overall bound", async () => {
		let clock = 0;
		const { backend, run } = pipelineSetup({
			now: () => clock,
			sleep: async ms => void (clock += ms),
			maxWait: 600_000,
			queuedWait: 3000,
		});
		backend.tasks.push(forecastTask());
		backend.runs.push(forecastRun({ status: "queued", metrics: null, baseline: null }));
		const result = await run({ task_id: 7 });
		expect(result.data).toMatchObject({ reason: "queued_too_long" });
		expect(clock).toBe(3000);
	});

	it("honours an abort between polls: no further polling, and the started run is reported", async () => {
		const controller = new AbortController();
		let polls = 0;
		const { backend, run } = pipelineSetup({
			sleep: async () => {
				polls += 1;
				controller.abort();
			},
		});
		backend.tasks.push(forecastTask());
		backend.runs.push(forecastRun({ status: "running", metrics: null, baseline: null }));
		const result = await run({ task_id: 7 }, controller.signal);
		expect(result.data).toMatchObject({ stage: "wait", reason: "aborted", experiment_id: 900 });
		expect(polls).toBe(1);
	});
});

describe("get_runs after forecast_pipeline", () => {
	const BASELINE_KEYS = [
		"verdict",
		"baseline_column",
		"scored_rows",
		"model_mae",
		"baseline_mae",
		"mae_delta",
		"mae_delta_pct",
		"mae_delta_ci95_low",
		"mae_delta_ci95_high",
		"mae_delta_ci_level_pct",
		"significant",
	];
	const baseline = forecastRun().baseline!;
	const runs: Array<[string, Partial<ForecastRun>]> = [
		["better", {}],
		["worse", { baseline: { ...baseline, mae_delta: 120.5, mae_delta_ci95: [40, 200], significant: true } }],
		["not significant", { baseline: { ...baseline, mae_delta: -80, mae_delta_ci95: [-300, 140], significant: false } }],
		["zero nomination MAE", { baseline: { ...baseline, baseline_mae: 0, mae_delta: 12, mae_delta_ci95: [5, 19], significant: true } }],
		["no baseline", { baseline: null }],
	];

	it.each(runs)("returns the same nomination comparison as the pipeline envelope for the finished run: %s", async (_name, overrides) => {
		const { backend, run, tools, paths } = pipelineSetup();
		backend.tasks.push(m1Task());
		backend.nextRun = forecastRun(overrides);
		const piped = await run({ task_id: 7, milestone: "M1" });
		const startedRuns = paths().filter(path => path === "POST /forecast-tasks/7/run").length;

		const listed = (await tools.find(tool => tool.name === "get_runs")!.execute("c2", { task_id: 7 } as never)).details as ToolEnvelope<Array<Record<string, unknown>>>;
		const pick = (data: Record<string, unknown>) => Object.fromEntries(BASELINE_KEYS.map(key => [key, data[key]]));
		expect(listed.outcome).toBe("ok");
		expect(listed.data[0]).toMatchObject({ experiment_id: 900, status: "completed" });
		expect(pick(listed.data[0]!)).toEqual(pick(piped.data as Record<string, unknown>));
		expect(listed.units).toMatchObject({ mae_delta_pct: "%", model_mae: "target unit" });
		// Reading the comparison needs no new run.
		expect(paths().filter(path => path === "POST /forecast-tasks/7/run")).toHaveLength(startedRuns);
	});

	it("returns the nomination fields for a completed run and none for a run that has not finished", async () => {
		const { backend, tools } = pipelineSetup();
		backend.tasks.push(m1Task());
		backend.runs.push(forecastRun({ experiment_id: 901, status: "running", metrics: null, baseline: null }), forecastRun({ experiment_id: 900 }));
		const { data } = (await tools.find(tool => tool.name === "get_runs")!.execute("c3", { task_id: 7 } as never)).details as ToolEnvelope<Array<Record<string, unknown>>>;
		expect(data[0]).not.toHaveProperty("verdict");
		expect(data[0]).not.toHaveProperty("baseline_mae");
		expect(data[1]).toMatchObject({ verdict: "better", baseline_mae: 4520.1, mae_delta: -339.7, mae_delta_pct: -7.5 });
	});
});

// ---------------------------------------------------------------------------
// Through AgentSession: scripted model, fake backend, real extensions.

const approve: Approver = async () => ({ approved: true, approver: "test" });

async function layerSession(options: {
	steps: ScriptStep[];
	tasks?: ForecastTask[];
	runs?: ForecastRun[];
	prompt?: string;
	extensions?: ExtensionFactory[];
	toolDeps?: Partial<ForecastToolDeps>;
}) {
	const backend = fakeBackend();
	backend.catalog = longCatalog();
	backend.tasks.push(...(options.tasks ?? []));
	backend.runs.push(...(options.runs ?? []));
	const scripted = scriptedModel(options.steps);
	const sessionFile = tempSessionFile();
	const tools: EzcTool[] = forecastTools({
		backend: createBackendClient({ baseUrl: backend.baseUrl, token: "jwt", fetch: (input, init) => backend.fetch(input, init) }),
		sleep: async () => {},
		...options.toolDeps,
	});
	const session = await AgentSession.create({
		model: scripted.model,
		streamFn: scripted.streamFn,
		sessionFile,
		tools,
		extensions: [approvalExtension(), ...(options.extensions ?? [claimCheckExtension(), shortCircuitExtension()])],
		approver: approve,
	});
	await session.prompt(options.prompt ?? "Run the forecast for task 7.");
	const entries = (type: string) =>
		(readFileSync(sessionFile, "utf8").trim().split("\n").slice(1).map(line => JSON.parse(line) as SessionEntry)).filter(
			entry => entry.type === "custom" && entry.customType === type,
		);
	const toolResults = session.messages.flatMap(message => (message.role === "toolResult" ? [message.details as ToolEnvelope<Record<string, unknown>>] : []));
	// Each request carries the whole transcript, so the last one holds every steer the model was given.
	const steers = (scripted.seen.at(-1)?.messages ?? []).filter(message => message.role === "user" && message.synthetic);
	return { backend, scripted, session, entries, toolResults, steers };
}

const PIPELINE_CALL: ScriptStep = { calls: [{ name: "forecast_pipeline", arguments: { task_id: 7 } }] };

describe("acceptance fixtures through AgentSession", () => {
	it("D2: weather issued after the milestone gate -> forecast_pipeline is blocked with the reason, nothing runs", async () => {
		const lateWeather = m1Task({ issued_covariates: { temp: { column: "temp_ecmwf_00z", lead_hours: 28 } } });
		const { backend, toolResults, session } = await layerSession({
			tasks: [lateWeather],
			steps: [PIPELINE_CALL, { text: "The pipeline was blocked: the temperature forecast was published after the M1 gate." }],
		});
		expect(toolResults).toHaveLength(1);
		expect(toolResults[0]).toMatchObject({ outcome: "blocked", data: { stage: "preflight" } });
		const issue = (toolResults[0]!.data.issues as Array<{ id: string; message: string }>)[0]!;
		expect(issue.id).toBe("milestone.temp.issued_late");
		expect(issue.message).toContain("M1 gate (09:00 on D-1)");
		expect(backend.requests.some(request => request.path.endsWith("/run"))).toBe(false);
		expect(session.lastOutcome).toBe("completed");
	});

	it("D3: nominatie / onbalans as covariates -> forecast_pipeline is blocked and names both columns", async () => {
		const leaky = forecastTask({ selected_covariates: ["temp", "Nominatie [kWh]", "onbalans_vol"] });
		const { backend, toolResults } = await layerSession({
			tasks: [leaky],
			steps: [PIPELINE_CALL, { text: "I cannot run it: two inputs are forbidden." }],
		});
		expect(toolResults[0]).toMatchObject({ outcome: "blocked" });
		const blocked = (toolResults[0]!.data.issues as Array<{ id: string }>).map(issue => issue.id);
		expect(blocked).toEqual(["forbidden_input.Nominatie [kWh]", "forbidden_input.onbalans_vol"]);
		expect(backend.requests.some(request => request.path.endsWith("/run"))).toBe(false);
	});

	it("D5: a number the model made up is flagged; an answer built from tool numbers is clean", async () => {
		const run = { tasks: [m1Task()], runs: [forecastRun()] };
		const fabricated = await layerSession({
			...run,
			steps: [PIPELINE_CALL, { text: "The model reaches an MAE of 3,732 kWh against 4,520 for the nomination, a 17.4% gain." }],
		});
		const [flag] = fabricated.entries(CLAIM_UNSUPPORTED_ENTRY);
		expect(flag?.type === "custom" && flag.data).toMatchObject({ mode: "warn", unsupported: [{ text: "3,732" }, { text: "17.4%" }] });
		expect(fabricated.entries(CLAIM_UNSUPPORTED_ENTRY)).toHaveLength(1);

		const grounded = await layerSession({
			...run,
			steps: [
				PIPELINE_CALL,
				{ text: "The model's MAE is 4,180 kWh against 4,520 for the nomination, 340 lower (95% interval -561 to -118), on 720 scored rows." },
			],
		});
		expect(grounded.entries(CLAIM_UNSUPPORTED_ENTRY)).toEqual([]);
		expect(grounded.entries(SHORT_CIRCUIT_STEER_ENTRY)).toEqual([]);
	});
});

describe("claim-check extension", () => {
	const fabricatedAnswer = { text: "The MAE is 3,732 kWh." };
	const withMode = (options: ClaimCheckOptions) => [claimCheckExtension(options)];

	it("warn mode records the numbers and leaves the conversation alone", async () => {
		const seen: string[] = [];
		const { steers, scripted } = await layerSession({
			runs: [forecastRun()],
			tasks: [forecastTask()],
			steps: [PIPELINE_CALL, fabricatedAnswer],
			extensions: withMode({ onUnsupported: report => void seen.push(...report.unsupported.map(u => u.text)) }),
		});
		expect(seen).toEqual(["3,732"]);
		expect(steers).toEqual([]);
		expect(scripted.seen).toHaveLength(2);
	});

	it("allows numbers the user wrote", async () => {
		const { entries } = await layerSession({
			prompt: "Task 7: is an MAE of 3,732 kWh realistic?",
			runs: [forecastRun()],
			tasks: [forecastTask()],
			steps: [PIPELINE_CALL, { text: "You mention 3,732 kWh; the run shows 4,180 kWh." }],
			extensions: withMode({}),
		});
		expect(entries(CLAIM_UNSUPPORTED_ENTRY)).toEqual([]);
	});

	it("block mode steers the model to cite tool numbers and accepts the corrected answer", async () => {
		const { steers, entries, scripted } = await layerSession({
			runs: [forecastRun()],
			tasks: [forecastTask()],
			steps: [PIPELINE_CALL, fabricatedAnswer, { text: "The run's MAE is 4,180 kWh." }],
			extensions: withMode({ mode: "block" }),
		});
		expect(steers).toHaveLength(1);
		expect(JSON.stringify(steers[0])).toContain("3,732");
		expect(scripted.seen).toHaveLength(3);
		expect(entries(CLAIM_UNSUPPORTED_ENTRY)).toHaveLength(1);
		expect(entries(CLAIM_UNRESOLVED_ENTRY)).toEqual([]);
	});

	it("block mode gives up after maxAttempts and records the unresolved answer", async () => {
		const { steers, entries, scripted, session } = await layerSession({
			runs: [forecastRun()],
			tasks: [forecastTask()],
			steps: [PIPELINE_CALL, fabricatedAnswer, fabricatedAnswer, fabricatedAnswer, { text: "never reached" }],
			extensions: withMode({ mode: "block", maxAttempts: 2 }),
		});
		expect(steers).toHaveLength(2);
		expect(scripted.seen).toHaveLength(4);
		expect(entries(CLAIM_UNSUPPORTED_ENTRY)).toHaveLength(3);
		expect(entries(CLAIM_UNRESOLVED_ENTRY)).toHaveLength(1);
		expect(session.lastOutcome).toBe("completed");
	});

	it("starts every prompt with a clean slate: tool numbers of run 1 do not support run 2", async () => {
		const backend = fakeBackend();
		backend.tasks.push(forecastTask());
		backend.runs.push(forecastRun());
		const scripted = scriptedModel([PIPELINE_CALL, { text: "MAE 4,180." }, { text: "Again: MAE 4,180." }]);
		const file = tempSessionFile();
		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: file,
			tools: forecastTools({ backend: createBackendClient({ baseUrl: backend.baseUrl, token: "t", fetch: backend.fetch }), sleep: async () => {} }),
			extensions: [approvalExtension(), claimCheckExtension()],
			approver: approve,
		});
		await session.prompt("run task 7");
		await session.prompt("what was the MAE?");
		const flagged = readFileSync(file, "utf8").split("\n").filter(line => line.includes(CLAIM_UNSUPPORTED_ENTRY));
		expect(flagged).toHaveLength(1);
		expect(flagged[0]).toContain("4,180");
	});
});

describe("short-circuit extension", () => {
	const claim: ScriptStep = { text: "I have started the forecast run for task 7." };

	it("steers once, then records the violation when the model still claims it", async () => {
		const flagged: string[] = [];
		const { steers, entries, scripted } = await layerSession({
			tasks: [forecastTask()],
			steps: [claim, claim, claim],
			extensions: [shortCircuitExtension({ onViolation: claims => void flagged.push(claims[0]!.sentence) })],
		});
		expect(steers).toHaveLength(1);
		expect(JSON.stringify(steers[0])).toContain("no tool that creates or runs anything succeeded");
		expect(entries(SHORT_CIRCUIT_STEER_ENTRY)).toHaveLength(1);
		expect(entries(SHORT_CIRCUIT_VIOLATION_ENTRY)).toHaveLength(1);
		expect(flagged).toEqual(["I have started the forecast run for task 7."]);
		expect(scripted.seen).toHaveLength(2);
	});

	it("is satisfied when the model corrects itself after the steer", async () => {
		const { entries } = await layerSession({
			tasks: [forecastTask()],
			steps: [claim, { text: "Correction: nothing was started yet. Shall I run it?" }],
			extensions: [shortCircuitExtension()],
		});
		expect(entries(SHORT_CIRCUIT_STEER_ENTRY)).toHaveLength(1);
		expect(entries(SHORT_CIRCUIT_VIOLATION_ENTRY)).toEqual([]);
	});

	it("accepts the claim after a simulate tool succeeded, including a run that lost to the baseline", async () => {
		const worse = forecastRun({ baseline: { ...forecastRun().baseline!, mae_delta: 90, mae_delta_ci95: [10, 170], significant: true } });
		const { toolResults, entries } = await layerSession({
			tasks: [forecastTask()],
			runs: [worse],
			steps: [PIPELINE_CALL, claim],
			extensions: [shortCircuitExtension()],
		});
		expect(toolResults[0]!.outcome).toBe("not_better_than_baseline");
		expect(entries(SHORT_CIRCUIT_STEER_ENTRY)).toEqual([]);
	});

	it("does not accept the claim after a blocked or failed pipeline", async () => {
		const blocked = await layerSession({
			tasks: [forecastTask({ selected_covariates: ["Nominatie [kWh]"] })],
			steps: [PIPELINE_CALL, claim, claim],
			extensions: [shortCircuitExtension()],
		});
		expect(blocked.toolResults[0]!.outcome).toBe("blocked");
		expect(blocked.entries(SHORT_CIRCUIT_VIOLATION_ENTRY)).toHaveLength(1);
	});

	it("counts a pipeline that timed out after starting the run as an action taken", async () => {
		let clock = 0;
		const { entries, toolResults } = await layerSession({
			tasks: [forecastTask()],
			runs: [forecastRun({ status: "running", metrics: null, baseline: null })],
			steps: [PIPELINE_CALL, { text: "I started the run; it is still going." }],
			extensions: [shortCircuitExtension()],
			toolDeps: { now: () => clock, sleep: async ms => void (clock += ms), pipelineMaxWaitMs: 3000, pollMs: 1000 },
		});
		expect(toolResults[0]).toMatchObject({ outcome: "failed", data: { reason: "timeout", action_taken: true } });
		expect(entries(SHORT_CIRCUIT_STEER_ENTRY)).toEqual([]);
	});

	it("reads claims in answers, skipping questions, plans, negations and conditionals", () => {
		const claims = (text: string) => findActionClaims(text).map(claim => claim.sentence);
		expect(claims("I created task 100. Next I will run it.")).toEqual(["I created task 100."]);
		expect(claims("Task 100 was created and the run has been submitted.")).toHaveLength(1);
		expect(claims("Shall I schedule it? I have not started anything. If I had run it, MAE would drop. Once created, it is queued.")).toEqual([]);
		expect(claims("The run completed with MAE 4,180.")).toEqual([]);
		expect(claims("We've just launched the pipeline.")).toHaveLength(1);
	});
});

describe("approval and abort", () => {
	it("abort while an approval is pending ends the run as aborted, never runs the tool, and tells the approver", async () => {
		let executed = 0;
		const sim = defineTool({
			name: "sim",
			description: "simulate",
			parameters: Type.Object({}),
			level: "simulate",
			replay: "never",
			run: async () => {
				executed += 1;
				return { outcome: "ok", data: {} };
			},
		});
		let approverSignal: AbortSignal | undefined;
		let sawAbort = false;
		let asked!: () => void;
		const pending = new Promise<void>(resolve => (asked = resolve));
		// Never answers: only the abort can release the session.
		const approver: Approver = (_request, signal) =>
			new Promise(() => {
				approverSignal = signal;
				signal?.addEventListener("abort", () => (sawAbort = true));
				asked();
			});
		const scripted = scriptedModel([{ calls: [{ name: "sim", arguments: {} }] }, { text: "never reached" }]);
		const sessionFile = tempSessionFile();
		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile,
			tools: [sim],
			extensions: [approvalExtension()],
			approver,
		});
		const events: string[] = [];
		session.subscribe(event => {
			if (event.type === "tool_approval_resolved") events.push(`${event.approved}:${event.aborted}`);
		});
		const run = session.prompt("simulate it");
		await pending;
		session.abort();
		expect(await run).toBe("aborted");
		expect(executed).toBe(0);
		expect(approverSignal?.aborted).toBe(true);
		expect(sawAbort).toBe(true);
		expect(events).toEqual(["false:true"]);
		const logged = readFileSync(sessionFile, "utf8")
			.trim()
			.split("\n")
			.map(line => JSON.parse(line) as SessionEntry)
			.filter(entry => entry.type === "custom" && entry.customType === APPROVAL_ENTRY);
		expect(logged).toHaveLength(1);
		expect(logged[0]).toMatchObject({ data: { toolName: "sim", approved: false, aborted: true, approver: "abort" } });
		expect(scripted.remaining()).toBe(1);
	});
});
