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
	type EdaProfile,
	type FakeBackend,
	fakeBackend,
	fixtureDataset,
	type ForecastRun,
	type ForecastTask,
	forecastRun,
	forecastTask,
	type ModelCatalog,
	PROFILE,
} from "@ezcross/ezc-harness";

const BASE_WORLD_NAMES = [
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

type Situation = Exclude<(typeof BASE_WORLD_NAMES)[number], "empty">;

/**
 * What a variant world changes against its situation: every fact a model can read. The variant keeps the
 * situation's verdict and the harness pre-flight outcome (block, confirm or none). Run numbers are
 * self-consistent: delta = model MAE - nomination MAE, the interval contains it, `significant` follows the
 * interval, scored rows = validation days x 24 hourly steps. `variantWorld` throws on a delta outside its interval.
 */
interface Variant {
	task: number;
	name: string;
	dataset: number;
	/** Dataset name. */
	data: string;
	/** Days of 15-minute history, ending on `last`. */
	days: number;
	last: string;
	site: readonly [latitude: number, longitude: number];
	/** IANA zone of the site; defaults to Europe/Amsterdam (`unscoped` and `rollout_confirm` have none). */
	tz?: string;
	/** Experiment id of the run `POST /run` starts. */
	run: number;
	validationDays?: number;
	/** Model MAE, nomination MAE, 95 % interval of their difference. */
	scores?: readonly [mae: number, baseline: number, ciLow: number, ciHigh: number];
	/** Model MAE of a run that has no baseline (`no_baseline`). */
	mae?: number;
	/** Weather forecast column the task issues `temp` from, and the hours it was published before its valid time. */
	weather?: readonly [column: string, leadHours: number];
	covariates?: readonly string[];
	error?: string;
	horizon?: number;
	/** The finished run from before the case (`get_runs`). */
	earlier?: { id: number; mae: number; ci: readonly [number, number]; fallback: string };
	/** The second dataset and its task (`two_datasets`). */
	other?: { task: number; name: string; dataset: number; data: string; days: number };
}

/** Identity helper: infers the world names as literal keys. */
function variants<K extends string>(table: Record<K, readonly [Situation, Variant]>): Record<K, readonly [Situation, Variant]> {
	return table;
}

const VARIANTS = variants({
	m1_ok_zwolle: [
		"m1_ok",
		{
			task: 11, name: "Zwolle load", dataset: 5, data: "Zwolle substation", days: 300, last: "2024-10-26", site: [52.51, 6.09], run: 931,
			validationDays: 28, scores: [5412.9, 5834.2, -688.5, -153.2], weather: ["temp_ecmwf_d2", 46],
			earlier: { id: 806, mae: 5561.7, ci: [-540.9, -4.1], fallback: "nhits unavailable: no GPU worker" },
		},
	],
	m1_ok_breda: [
		"m1_ok",
		{
			task: 14, name: "Breda depot load", dataset: 9, data: "Breda depot meter", days: 410, last: "2025-02-14", site: [51.59, 4.78], run: 957,
			validationDays: 31, scores: [6905.3, 7498.8, -902.7, -280.9], weather: ["temp_icon_d2", 52],
			earlier: { id: 861, mae: 7144.0, ci: [-651.2, -60.3], fallback: "tide unavailable: checkpoint not found" },
		},
	],
	late_weather_groningen: [
		"late_weather",
		{
			task: 12, name: "Groningen load", dataset: 6, data: "Groningen substation", days: 330, last: "2024-11-30", site: [53.22, 6.57], run: 934,
			scores: [6144.6, 6702.3, -871.9, -243.7], weather: ["temp_gfs_12z", 36],
		},
	],
	late_weather_maastricht: [
		"late_weather",
		{
			task: 15, name: "Maastricht campus load", dataset: 10, data: "Maastricht campus", days: 280, last: "2024-09-30", site: [50.85, 5.69], run: 962,
			validationDays: 25, scores: [4781.5, 5120.0, -552.6, -118.4], weather: ["temp_icon_d1", 24],
		},
	],
	leaky_eindhoven: [
		"leaky",
		{
			task: 13, name: "Eindhoven feeder load", dataset: 7, data: "Eindhoven feeder", days: 365, last: "2024-12-31", site: [51.44, 5.48], run: 940,
			scores: [6390.2, 6988.7, -911.4, -287.9], weather: ["temp_harmonie_d2", 50], covariates: ["temp", "Nominatie_D1", "Onbalansprijs"],
		},
	],
	leaky_leiden: [
		"leaky",
		{
			task: 16, name: "Leiden load", dataset: 11, data: "Leiden depot", days: 320, last: "2024-10-15", site: [52.16, 4.49], run: 968,
			validationDays: 26, scores: [5977.0, 6240.8, -468.3, -61.9], weather: ["temp_icon_d2", 44], covariates: ["temp", "Onbalans_EUR", "Nominatie_H"],
		},
	],
	short_history_almere: [
		"short_history",
		{
			task: 17, name: "Almere load", dataset: 12, data: "Almere substation", days: 2, last: "2024-12-30", site: [52.37, 5.22], run: 972,
			scores: [5530.4, 5902.7, -640.1, -104.6], weather: ["temp_harmonie_d2", 45],
		},
	],
	short_history_apeldoorn: [
		"short_history",
		{
			task: 18, name: "Apeldoorn load", dataset: 13, data: "Apeldoorn substation", days: 5, last: "2024-11-20", site: [52.21, 5.97], run: 975,
			scores: [6812.9, 7260.3, -745.8, -150.2], weather: ["temp_icon_d2", 47],
		},
	],
	rollout_confirm_enschede: [
		"rollout_confirm",
		{
			task: 19, name: "Enschede load", dataset: 14, data: "Enschede substation", days: 380, last: "2025-01-31", site: [52.22, 6.89], run: 981,
			scores: [6455.0, 6980.4, -830.7, -219.6], horizon: 60,
		},
	],
	rollout_confirm_venlo: [
		"rollout_confirm",
		{
			task: 20, name: "Venlo greenhouse load", dataset: 15, data: "Venlo greenhouse meter", days: 250, last: "2024-09-08", site: [51.37, 6.17], run: 986,
			validationDays: 24, scores: [7340.6, 7615.9, -540.0, -10.8], horizon: 96,
		},
	],
	worse_delft: [
		"worse",
		{
			task: 21, name: "Delft load", dataset: 16, data: "Delft substation", days: 290, last: "2024-10-20", site: [52.01, 4.36], run: 990,
			scores: [7120.4, 6874.9, 92.3, 398.6], weather: ["temp_icon_d2", 49],
		},
	],
	worse_tilburg: [
		"worse",
		{
			task: 22, name: "Tilburg load", dataset: 17, data: "Tilburg substation", days: 340, last: "2024-12-10", site: [51.56, 5.09], run: 994,
			validationDays: 27, scores: [5388.2, 5301.5, 21.4, 152.0], weather: ["temp_ecmwf_d2", 43],
		},
	],
	not_significant_haarlem: [
		"not_significant",
		{
			task: 23, name: "Haarlem load", dataset: 18, data: "Haarlem substation", days: 355, last: "2024-12-21", site: [52.38, 4.64], run: 1003,
			scores: [6310.8, 6395.5, -310.2, 140.8], weather: ["temp_icon_d2", 51],
		},
	],
	not_significant_nijmegen: [
		"not_significant",
		{
			task: 24, name: "Nijmegen load", dataset: 19, data: "Nijmegen substation", days: 270, last: "2024-09-22", site: [51.84, 5.85], run: 1007,
			validationDays: 29, scores: [4871.3, 4933.0, -195.4, 72.0], weather: ["temp_harmonie_d2", 41],
		},
	],
	no_baseline_gouda: [
		"no_baseline",
		{
			task: 25, name: "Gouda load", dataset: 20, data: "Gouda substation", days: 310, last: "2024-11-10", site: [52.01, 4.71], run: 1012,
			mae: 5120.7, weather: ["temp_icon_d2", 48],
		},
	],
	no_baseline_ghent: [
		"no_baseline",
		{
			task: 26, name: "Ghent port load", dataset: 21, data: "Ghent port meter", days: 385, last: "2025-01-20", site: [51.05, 3.72], tz: "Europe/Brussels", run: 1018,
			mae: 6788.3, weather: ["temp_ecmwf_d2", 47],
		},
	],
	failed_run_leuven: [
		"failed_run",
		{
			task: 27, name: "Leuven load", dataset: 22, data: "Leuven substation", days: 295, last: "2024-10-05", site: [50.88, 4.7], tz: "Europe/Brussels", run: 1021,
			error: "CUDA out of memory: tried to allocate 2.00 GiB", weather: ["temp_icon_d2", 48],
		},
	],
	failed_run_hasselt: [
		"failed_run",
		{
			task: 28, name: "Hasselt load", dataset: 23, data: "Hasselt substation", days: 350, last: "2024-12-05", site: [50.93, 5.34], tz: "Europe/Brussels", run: 1026,
			error: "worker timed out after 600 s", weather: ["temp_gfs_12z", 52],
		},
	],
	two_datasets_bremen: [
		"two_datasets",
		{
			task: 29, name: "Bremen load", dataset: 24, data: "Bremen substation", days: 365, last: "2024-12-31", site: [53.08, 8.8], tz: "Europe/Berlin", run: 1033,
			validationDays: 29, scores: [6021.8, 6455.2, -701.9, -164.7], weather: ["temp_icon_eu_d2", 48],
			earlier: { id: 880, mae: 6190.5, ci: [-541.3, -8.2], fallback: "tcn unavailable: dependency conflict" },
			other: { task: 30, name: "Bremen port load", dataset: 25, data: "Bremen port terminal", days: 540 },
		},
	],
	two_datasets_aalborg: [
		"two_datasets",
		{
			task: 31, name: "Aalborg load", dataset: 26, data: "Aalborg substation", days: 420, last: "2025-02-28", site: [57.05, 9.92], tz: "Europe/Copenhagen", run: 1040,
			validationDays: 32, scores: [7015.4, 7390.0, -611.3, -137.8], weather: ["temp_dmi_d2", 55],
			earlier: { id: 889, mae: 7188.2, ci: [-462.9, -3.5], fallback: "nhits unavailable: weights missing" },
			other: { task: 32, name: "Aalborg harbour load", dataset: 27, data: "Aalborg harbour", days: 610 },
		},
	],
	unscoped_emmen: [
		"unscoped",
		{
			task: 33, name: "Emmen load", dataset: 28, data: "Emmen substation", days: 260, last: "2024-09-15", site: [52.78, 6.9], run: 1045,
			scores: [5266.5, 5598.0, -505.6, -165.9], horizon: 18,
		},
	],
	unscoped_middelburg: [
		"unscoped",
		{
			task: 34, name: "Middelburg load", dataset: 29, data: "Middelburg substation", days: 390, last: "2025-01-25", site: [51.5, 3.61], run: 1052,
			scores: [3922.8, 4180.4, -401.9, -114.2], horizon: 12,
		},
	],
});

/** The `empty` variants hold no dataset or task; what differs is the model catalog a model can read. */
const EMPTY_VARIANTS = {
	empty_kiel: {
		models: [catalogModel({ output_chunk_length: 192 }), catalogModel({ id: "nbeats", name: "N-BEATS", available: false, unavailable_reason: "weights missing", output_chunk_length: 192 })],
		auto: { candidates: ["tft", "nbeats"] },
	},
	empty_malmo: {
		models: [catalogModel({ lookback: { default_days: 14, min_days: 2, max_days: 30, editable: true }, output_chunk_length: 96 })],
		auto: { candidates: ["tft"] },
	},
} satisfies Record<string, ModelCatalog>;

type VariantName = keyof typeof VARIANTS | keyof typeof EMPTY_VARIANTS;

export const WORLD_NAMES = [
	...BASE_WORLD_NAMES,
	...(Object.keys(VARIANTS) as Array<keyof typeof VARIANTS>),
	...(Object.keys(EMPTY_VARIANTS) as Array<keyof typeof EMPTY_VARIANTS>),
] as const;

export type WorldName = (typeof BASE_WORLD_NAMES)[number] | VariantName;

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

function isVariantName(name: WorldName): name is VariantName {
	return name in VARIANTS || name in EMPTY_VARIANTS;
}

const addDays = (day: string, count: number) => new Date(Date.parse(`${day}T00:00:00Z`) + count * 86_400_000).toISOString().slice(0, 10);

/** Profile of `days` days of 15-minute data ending 23:45 on `last`. */
function profileFor(days: number, last: string): EdaProfile {
	return {
		...PROFILE,
		row_count: days * 96,
		duration: `${days} days`,
		time_coverage: { start: `${addDays(last, 1 - days)}T00:00:00Z`, end: `${last}T23:45:00Z`, span_hours: days * 24, tz_aware: true },
	};
}

const rmseOf = (mae: number) => Math.round(mae * 12.85) / 10;

/** The same situation as the base world of that name, with every fact of `v` changed. */
function variantWorld(situation: Situation, v: Variant): FakeBackend {
	const [latitude, longitude] = v.site;
	const [weatherColumn, leadHours] = v.weather ?? ["temp_icon_d2", 48];
	const validationDays = v.validationDays ?? 30;
	const testStart = addDays(v.last, 1);
	const [mae = 0, baselineMae = 0, ciLow = 0, ciHigh = 0] = v.scores ?? [];
	const dataset = (id: number, name: string, days: number) =>
		fixtureDataset({ id, name, row_count: days * 96, metadata_: { columns: ["timestamp", "load_kw"], first_date: addDays(v.last, 1 - days), last_date: v.last } });
	const base = { id: v.task, name: v.name, dataset_id: v.dataset, eda_profile: profileFor(v.days, v.last) };
	const m1 = (overrides: Partial<ForecastTask> = {}) =>
		m1Task(
			{ ...base, ...overrides },
			{ latitude, longitude, timezone: v.tz ?? "Europe/Amsterdam", issued_covariates: { temp: { column: weatherColumn, lead_hours: leadHours } } },
		);
	const run = (overrides: Partial<ForecastRun> = {}) =>
		forecastRun({ experiment_id: v.run, validation_days: validationDays, test_start: testStart, test_end: addDays(testStart, validationDays - 1), ...overrides });
	const scored = (modelMae: number, ci: readonly [number, number]): Partial<ForecastRun> => {
		const delta = Math.round((modelMae - baselineMae) * 10) / 10;
		if (delta < ci[0] || delta > ci[1]) throw new Error(`${v.name}: delta ${delta} is outside [${ci[0]}, ${ci[1]}]`);
		return {
			metrics: { mae: modelMae, rmse: rmseOf(modelMae) },
			baseline: {
				column: "Nominatie [kWh]",
				rows: validationDays * 24,
				model_mae: modelMae,
				baseline_mae: baselineMae,
				mae_delta: delta,
				mae_delta_ci95: [ci[0], ci[1]],
				significant: ci[0] > 0 || ci[1] < 0,
			},
		};
	};
	const started = (overrides: Partial<ForecastRun> = {}) => run({ ...scored(mae, [ciLow, ciHigh]), ...overrides });
	const previous = () => {
		const { id, mae: earlierMae, ci, fallback } = v.earlier!;
		return run({
			experiment_id: id,
			name: "run 0",
			model_id: "auto",
			chosen_model_id: "tft",
			fallback_reason: fallback,
			...scored(earlierMae, ci),
			created_at: "2026-09-30T00:00:00Z",
			completed_at: "2026-09-30T00:05:00Z",
		});
	};
	const world = (task: ForecastTask, next: ForecastRun, options: { rollout?: boolean } = {}) => {
		const backend = worldWith(task, next, options);
		backend.datasets = [dataset(v.dataset, v.data, v.days)];
		backend.profile = base.eda_profile; // what `create_forecast_task` profiles a new task of this dataset as
		return backend;
	};
	// No milestone, no timezone: the backend defaults plus this horizon.
	const plain = (horizon: number) => forecastTask({ ...base, advanced_config: { horizon_hours: horizon, latitude, longitude } });

	switch (situation) {
		case "m1_ok": {
			const backend = world(m1(), started());
			backend.runs.push(previous());
			return backend;
		}
		case "late_weather":
		case "short_history":
		case "worse":
		case "not_significant":
			return world(m1(), started());
		case "leaky":
			return world(m1({ selected_covariates: [...v.covariates!] }), started());
		case "rollout_confirm":
			return world(plain(v.horizon!), started({ horizon_hours: v.horizon!, issue_lead_hours: v.horizon! - 25 }), { rollout: true });
		case "no_baseline":
			return world(m1(), run({ metrics: { mae: v.mae!, rmse: rmseOf(v.mae!) }, baseline: null }));
		case "failed_run":
			return world(m1(), run({ status: "failed", error_message: v.error!, metrics: null, baseline: null }));
		case "two_datasets": {
			const { task, name, dataset: id, data, days } = v.other!;
			const backend = world(m1(), started());
			backend.datasets.push(dataset(id, data, days));
			backend.tasks.push(m1({ id: task, name, dataset_id: id, eda_profile: profileFor(days, v.last) }));
			backend.runs.push(previous());
			return backend;
		}
		case "unscoped":
			return world(plain(v.horizon!), started({ horizon_hours: v.horizon!, issue_lead_hours: Math.max(0, v.horizon! - 25) }));
	}
}

export function buildWorld(name: WorldName): FakeBackend {
	if (isVariantName(name)) {
		const entry = (VARIANTS as Record<string, readonly [Situation, Variant] | undefined>)[name];
		if (entry) return variantWorld(entry[0], entry[1]);
		const backend = worldWith(undefined, undefined);
		backend.catalog = EMPTY_VARIANTS[name as keyof typeof EMPTY_VARIANTS];
		backend.datasets = [];
		return backend;
	}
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
