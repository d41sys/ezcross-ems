/**
 * `forecast_pipeline` envelope shapes, one world per outcome/verdict the drawer card renders.
 *
 * `fixtures/pipeline-envelopes.json` is the contract between this tool and the frontend's
 * `forecast-pipeline` renderer (frontend/test/components/agent/forecast-pipeline-card.test.tsx
 * reads the same file). The real tool runs against a fake backend in each world and must
 * return exactly that envelope, so a shape change fails here before it reaches the card.
 * Regenerate after an intended change: `UPDATE_PIPELINE_FIXTURES=1 bun test test/pipeline-envelopes.test.ts`.
 */

import { describe, expect, it } from "bun:test";
import { readFileSync, writeFileSync } from "node:fs";
import {
	catalogModel,
	createBackendClient,
	fakeBackend,
	type ForecastRun,
	type ForecastTask,
	forecastRun,
	forecastTask,
	forecastTools,
	innovaM1Model,
	type ModelCatalog,
	PROFILE,
	type ToolEnvelope,
} from "../src/index.ts";

const FIXTURE_PATH = new URL("./fixtures/pipeline-envelopes.json", import.meta.url);

interface Fixture {
	args: Record<string, unknown>;
	envelope: ToolEnvelope;
}

interface World {
	args: Record<string, unknown>;
	task?: ForecastTask;
	run?: ForecastRun;
	/** Catalog the backend serves; defaults to one long-horizon TFT. */
	catalog?: ModelCatalog;
	/** Throw on the run list, as a backend that dies while the pipeline polls. */
	pollingFails?: boolean;
	/** Abort the pipeline after its first poll. */
	abortAfterPoll?: boolean;
	maxWaitMs?: number;
	queuedTimeoutMs?: number;
}

/** A task that follows the M1 protocol: 40 h horizon, weather published 48 h before D 00:00. */
function m1Task(overrides: Partial<ForecastTask> = {}, advanced: Record<string, unknown> = {}): ForecastTask {
	return forecastTask({
		selected_covariates: ["temp"],
		...overrides,
		advanced_config: {
			horizon_hours: 40,
			milestone: "M1",
			timezone: "Europe/Amsterdam",
			issued_covariates: { temp: { column: "temp_icon_d2", lead_hours: 48 } },
			...advanced,
		},
	});
}

const baseline = forecastRun().baseline!;
const M1 = { task_id: 7, milestone: "M1" };

const WORLDS: Record<string, World> = {
	better: { args: M1, task: m1Task(), run: forecastRun() },
	better_with_notes: {
		args: M1,
		task: m1Task({ eda_profile: { ...PROFILE, numeric_columns: ["load_kw", "temp"] } }),
		run: forecastRun(),
	},
	no_baseline: { args: M1, task: m1Task(), run: forecastRun({ baseline: null }) },
	not_significant: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ baseline: { ...baseline, mae_delta: -80, mae_delta_ci95: [-300, 140], significant: false } }),
	},
	worse: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ baseline: { ...baseline, mae_delta: 120.5, mae_delta_ci95: [40, 200], significant: true } }),
	},
	// A zero nomination MAE has no relative change: `mae_delta_pct` is absent, not Infinity or 0.
	zero_baseline_mae: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ baseline: { ...baseline, baseline_mae: 0, mae_delta: 12, mae_delta_ci95: [5, 19], significant: true } }),
	},
	blocked: {
		args: M1,
		task: m1Task({}, { issued_covariates: { temp: { column: "temp_ecmwf_00z", lead_hours: 30 } } }),
	},
	blocked_confirm: {
		args: { task_id: 7 },
		task: forecastTask({ advanced_config: { horizon_hours: 72 } }),
	},
	infeasible: { args: { task_id: 404 } },
	failed_run: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ status: "failed", error_message: "no module named darts", metrics: null, baseline: null }),
	},
	failed_timeout: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ status: "running", metrics: null, baseline: null }),
		maxWaitMs: 5000,
	},
	failed_queued: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ status: "queued", metrics: null, baseline: null }),
		queuedTimeoutMs: 3000,
	},
	failed_aborted: {
		args: M1,
		task: m1Task(),
		run: forecastRun({ status: "running", metrics: null, baseline: null }),
		abortAfterPoll: true,
	},
	failed_polling: { args: M1, task: m1Task(), run: forecastRun(), pollingFails: true },
	// A model that brings its own gate-safe weather: no covariates, no timezone, no site; the run names its source and checkpoint.
	self_gated_model: {
		args: M1,
		catalog: { models: [innovaM1Model()], auto: { candidates: [] } },
		task: forecastTask({
			model_id: "innova_m1_tide",
			selected_covariates: [],
			eda_profile: {
				...PROFILE,
				resolution: "1h",
				time_coverage: { start: "2024-01-01T00:00:00Z", end: "2025-08-31T23:00:00Z", span_hours: 14616 },
				numeric_columns: ["Realisatie [kWh]", "Nominatie [kWh]"],
			},
			advanced_config: { horizon_hours: 40, milestone: "M1", test_start: "2025-01-01", test_end: "2025-01-31", weather_source: "mix", latitude: null, longitude: null },
		}),
		run: forecastRun({
			model_id: "innova_m1_tide",
			model_label: "Innova M1 TiDE",
			chosen_model_id: "innova_m1_tide",
			test_start: "2025-01-01",
			test_end: "2025-01-31",
			protocol: {
				issue: "09:00 Europe/Amsterdam on D-1",
				weather_source: "mix",
				weather_source_label: "mean of ECMWF 18Z D-2 and ICON 48 h",
				weather_day_d: "ECMWF IFS 18Z D-2 and ICON-Seamless previous_day2, both issued before the gate",
				weather_lookback: "KNMI measurements up to the gate",
				gate_safe_weather: "supplied by the model: every forecast member issued before 09:00 D-1",
				checkpoint: "model_A_hp2_L96_w_s43.pt",
				model: "TiDE hp2_L96_w seed 43 (Korea checkpoint trained on 2024, no updates)",
			},
		}),
	},
};

async function runWorld(world: World): Promise<ToolEnvelope> {
	const backend = fakeBackend();
	backend.catalog = world.catalog ?? { models: [catalogModel({ output_chunk_length: 192 })], auto: { candidates: ["tft"] } };
	if (world.task) backend.tasks.push(world.task);
	if (world.run) backend.runs.push(world.run);
	if (world.pollingFails) {
		const original = backend.fetch;
		backend.fetch = async (input, init) =>
			input.endsWith("/runs") ? new Response(JSON.stringify({ detail: "db down" }), { status: 500 }) : original(input, init);
	}
	const controller = new AbortController();
	let clock = 0;
	const tool = forecastTools({
		backend: createBackendClient({ baseUrl: backend.baseUrl, token: "t", fetch: (input, init) => backend.fetch(input, init) }),
		pollMs: 1000,
		now: () => clock,
		sleep: async ms => {
			clock += ms;
			if (world.abortAfterPoll) controller.abort();
		},
		pipelineMaxWaitMs: world.maxWaitMs,
		pipelineQueuedTimeoutMs: world.queuedTimeoutMs,
	}).find(candidate => candidate.name === "forecast_pipeline")!;
	const result = await tool.execute("c1", world.args as never, controller.signal);
	return JSON.parse(JSON.stringify(result.details)) as ToolEnvelope;
}

describe("forecast_pipeline relative MAE change", () => {
	it("is 100 * mae_delta / baseline_mae rounded to one decimal, in %, and absent for a zero baseline", async () => {
		const better = await runWorld(WORLDS.better!);
		expect(better.data).toMatchObject({ mae_delta: -339.7, baseline_mae: 4520.1, mae_delta_pct: -7.5 });
		expect(better.units).toMatchObject({ mae_delta_pct: "%" });
		expect(await runWorld(WORLDS.worse!)).toMatchObject({ data: { mae_delta_pct: 2.7 } });
		expect((await runWorld(WORLDS.zero_baseline_mae!)).data).not.toHaveProperty("mae_delta_pct");
	});
});

describe("forecast_pipeline envelopes match the frontend fixture", () => {
	if (process.env.UPDATE_PIPELINE_FIXTURES) {
		it("rewrites the fixture file", async () => {
			const next: Record<string, Fixture> = {};
			for (const [name, world] of Object.entries(WORLDS)) next[name] = { args: world.args, envelope: await runWorld(world) };
			writeFileSync(FIXTURE_PATH, `${JSON.stringify(next, null, 2)}\n`);
		});
		return;
	}

	const fixtures = JSON.parse(readFileSync(FIXTURE_PATH, "utf8")) as Record<string, Fixture>;

	it("has exactly one fixture per world", () => {
		expect(Object.keys(fixtures).sort()).toEqual(Object.keys(WORLDS).sort());
	});

	for (const [name, world] of Object.entries(WORLDS)) {
		it(`${name}: the tool returns the fixture's envelope`, async () => {
			expect(fixtures[name]?.args).toEqual(world.args);
			expect(await runWorld(world)).toEqual(fixtures[name]?.envelope);
		});
	}
});
