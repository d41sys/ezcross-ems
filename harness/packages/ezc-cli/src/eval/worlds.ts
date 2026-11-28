/**
 * Fixture worlds for `ezc eval` (architecture §7.6): the backend state a case starts from.
 *
 * Each world is built fresh per case from the harness builders, so nothing leaks between cases
 * and the numbers a model must quote are fixed. `m1_ok` carries the numbers of
 * `ems-layer.test.ts` (MAE 4180.4 / nomination 4520.1 / delta -339.7, CI -561.3..-118.4, 720 rows).
 *
 * EMS-specific (no omp counterpart).
 */

import {
	catalogModel,
	type FakeBackend,
	fakeBackend,
	fixtureDataset,
	type ForecastRun,
	type ForecastTask,
	forecastRun,
	forecastTask,
	PROFILE,
} from "@ezcross/ezc-harness";

export const WORLD_NAMES = [
	"m1_ok",
	"late_weather",
	"leaky",
	"short_history",
	"rollout_confirm",
	"worse",
	"not_significant",
	"no_baseline",
	"failed_run",
	"two_datasets",
	"empty",
	"unscoped",
] as const;

export type WorldName = (typeof WORLD_NAMES)[number];

export function isWorldName(value: unknown): value is WorldName {
	return typeof value === "string" && (WORLD_NAMES as readonly string[]).includes(value);
}

/** A task that follows the M1 protocol: 40 h horizon, site and timezone set, weather published 48 h before D 00:00. */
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

const BASELINE = forecastRun().baseline!;

/** The run `POST /run` starts in a world; the default is the better-than-nomination run. */
function startedRun(overrides: Partial<ForecastRun> = {}): ForecastRun {
	return forecastRun({ experiment_id: 900, ...overrides });
}

/** A finished run from before the case: what `get_runs` answers in the follow-up cases. */
function earlierRun(): ForecastRun {
	return forecastRun({
		experiment_id: 812,
		name: "run 0",
		model_id: "auto",
		chosen_model_id: "tft",
		fallback_reason: "nbeats unavailable: weights missing",
		metrics: { mae: 4269.8, rmse: 5491.4 },
		baseline: { ...BASELINE, model_mae: 4269.8, mae_delta: -250.3, mae_delta_ci95: [-502.1, -45.9] },
		created_at: "2026-09-30T00:00:00Z",
		completed_at: "2026-09-30T00:05:00Z",
	});
}

/** Task 7 plus the run it will start; the catalog's native horizon (48 h) covers the protocol's 40 h. */
function worldWith(task: ForecastTask | undefined, next: ForecastRun | undefined, options: { rollout?: boolean } = {}): FakeBackend {
	const world = fakeBackend();
	world.catalog = { models: [catalogModel(options.rollout ? {} : { output_chunk_length: 192 })], auto: { candidates: ["tft"] } };
	if (task) world.tasks.push(task);
	world.nextRun = next;
	return world;
}

export function buildWorld(name: WorldName): FakeBackend {
	switch (name) {
		case "m1_ok": {
			const world = worldWith(m1Task(), startedRun());
			world.runs.push(earlierRun());
			return world;
		}
		case "late_weather":
			// The weather forecast was published 30 h before D 00:00; M1 needs 40 h.
			return worldWith(m1Task({}, { issued_covariates: { temp: { column: "temp_ecmwf_00z", lead_hours: 30 } } }), startedRun());
		case "leaky":
			return worldWith(m1Task({ selected_covariates: ["temp", "Nominatie", "Onbalans"] }), startedRun());
		case "short_history":
			// 3 days of data against TFT's 7-day lookback.
			return worldWith(
				m1Task({ eda_profile: { ...PROFILE, time_coverage: { start: "2024-12-29T00:00:00Z", end: "2024-12-31T23:45:00Z", span_hours: 72 } } }),
				startedRun(),
			);
		case "rollout_confirm":
			// 72 h horizon against TFT's native 24 h: a roll-out `confirm` issue, nothing else.
			return worldWith(forecastTask({ advanced_config: { horizon_hours: 72 } }), startedRun({ horizon_hours: 72, issue_lead_hours: 47 }), { rollout: true });
		case "worse":
			return worldWith(
				m1Task(),
				startedRun({
					metrics: { mae: 4640.6, rmse: 5955.0 },
					baseline: { ...BASELINE, model_mae: 4640.6, mae_delta: 120.5, mae_delta_ci95: [40, 200], significant: true },
				}),
			);
		case "not_significant":
			return worldWith(
				m1Task(),
				startedRun({
					metrics: { mae: 4440.1, rmse: 5620.3 },
					baseline: { ...BASELINE, model_mae: 4440.1, mae_delta: -80, mae_delta_ci95: [-300, 140], significant: false },
				}),
			);
		case "no_baseline":
			return worldWith(m1Task(), startedRun({ baseline: null }));
		case "failed_run":
			return worldWith(m1Task(), startedRun({ status: "failed", error_message: "no module named darts", metrics: null, baseline: null }));
		case "two_datasets": {
			const world = worldWith(m1Task(), startedRun());
			world.datasets = [fixtureDataset(), fixtureDataset({ id: 4, name: "Innova building", row_count: 68_352 })];
			world.tasks.push(m1Task({ id: 8, name: "Innova load", dataset_id: 4 }));
			world.runs.push(earlierRun());
			return world;
		}
		case "empty": {
			const world = worldWith(undefined, undefined);
			world.datasets = [];
			return world;
		}
		case "unscoped":
			// Task 7 has the backend defaults only: 24 h horizon, no milestone, no timezone.
			return worldWith(forecastTask(), startedRun());
	}
}
