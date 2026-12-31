/**
 * Forecast tools on the EMS tool contract (architecture §7.1).
 *
 * Tool contract adapted from omp's tool definitions (packages/coding-agent);
 * rewritten for @ezcross/ezc-harness from the Pi-based prototype's forecast
 * tools. Each atomic tool wraps one REST endpoint; `forecast_pipeline` is the
 * code-level skill that chains preflight, run, wait and post-check (omp has no
 * counterpart; research H3). Data egress rule: results carry
 * metadata and aggregates only (columns, coverage, metrics), never raw series,
 * because every result is sent to the model provider.
 */

import { Type } from "@sinclair/typebox";
import { defineTool, type EzcTool, type ToolEnvelope } from "../tool.ts";
import { BackendError, type BackendClient, type EdaProfile, FORECAST_TYPES, type ForecastRun, type ForecastTask } from "./backend.ts";
import { type PreflightConfig, preflight, unresolved } from "./preflight.ts";

export interface ForecastToolDeps {
	backend: BackendClient;
	/** Delay between `get_runs` / `forecast_pipeline` polls; tests shorten it. */
	pollMs?: number;
	/** Resolves after `ms`; must stop early when `signal` aborts. Tests inject an instant one. */
	sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
	/** Wall clock in ms; tests inject a fake one so `forecast_pipeline` timeouts are deterministic. */
	now?: () => number;
	/** `forecast_pipeline` gives up waiting for a run after this long (default 15 min). */
	pipelineMaxWaitMs?: number;
	/** ...and reports "no worker" when the run is still queued after this long (default 2 min). */
	pipelineQueuedTimeoutMs?: number;
	/** Passed to preflight (forbidden inputs, milestone table). */
	preflight?: PreflightConfig;
}

const ForecastTypeParam = Type.Union(FORECAST_TYPES.map(value => Type.Literal(value)), {
	description: "What is forecast",
});

const PreflightIssueSchema = Type.Object({
	id: Type.String(),
	severity: Type.Union([Type.Literal("block"), Type.Literal("confirm"), Type.Literal("info")]),
	message: Type.String(),
	source: Type.String(),
});

const DatasetSummarySchema = Type.Object({
	id: Type.Integer(),
	name: Type.String(),
	category: Type.String(),
	rows: Type.Union([Type.Integer(), Type.Null()]),
	column_count: Type.Union([Type.Integer(), Type.Null()]),
	columns: Type.Union([Type.Array(Type.String()), Type.Null()]),
	first_date: Type.Union([Type.String(), Type.Null()]),
	last_date: Type.Union([Type.String(), Type.Null()]),
});

const TaskSummaryFields = {
	id: Type.Integer(),
	name: Type.String(),
	forecast_type: ForecastTypeParam,
	dataset_id: Type.Union([Type.Integer(), Type.Null()]),
	target_column: Type.Union([Type.String(), Type.Null()]),
	timestamp_column: Type.Union([Type.String(), Type.Null()]),
	model_id: Type.String(),
	covariates: Type.Array(Type.String()),
	horizon_hours: Type.Number(),
	test_range: Type.Union([Type.String(), Type.Null()]),
	auto_candidates: Type.Union([Type.Array(Type.String()), Type.Null()]),
	profiled: Type.Boolean(),
	latest_experiment_id: Type.Union([Type.Integer(), Type.Null()]),
};

const TaskSummarySchema = Type.Object(TaskSummaryFields);

const GateSafeWeatherSchema = Type.Object({
	milestone: Type.String(),
	gate: Type.String(),
	timezone: Type.String(),
	description: Type.String(),
	weather_sources: Type.Array(Type.Object({ value: Type.String(), label: Type.String() })),
	default_weather_source: Type.Union([Type.String(), Type.Null()]),
});

const ModelCatalogOutputSchema = Type.Object({
	auto_candidates: Type.Array(Type.String()),
	models: Type.Array(
		Type.Object({
			id: Type.String(),
			name: Type.String(),
			available: Type.Boolean(),
			unavailable_reason: Type.Union([Type.String(), Type.Null()]),
			required_covariates: Type.Array(Type.String()),
			training_period: Type.Union([Type.Object({ start: Type.String(), end: Type.String() }), Type.Null()]),
			resolution_minutes: Type.Union([Type.Number(), Type.Null()]),
			native_horizon_steps: Type.Union([Type.Number(), Type.Null()]),
			lookback_days: Type.Union([Type.Number(), Type.Null()]),
			gate_safe_weather: Type.Optional(GateSafeWeatherSchema),
		}),
	),
});

const RunSummaryFields = {
	experiment_id: Type.Integer(),
	status: Type.String(),
	progress_pct: Type.Union([Type.Number(), Type.Null()]),
	requested_model: Type.String(),
	model_used: Type.String(),
	fallback_reason: Type.Union([Type.String(), Type.Null()]),
	primary_metric: Type.Union([Type.String(), Type.Null()]),
	metrics: Type.Union([Type.Record(Type.String(), Type.Number()), Type.Null()]),
	horizon_hours: Type.Union([Type.Number(), Type.Null()]),
	issue_lead_hours: Type.Union([Type.Number(), Type.Null()]),
	validation_days: Type.Union([Type.Number(), Type.Null()]),
	test_range: Type.Union([Type.String(), Type.Null()]),
	weather_source: Type.Optional(Type.String()),
	weather_source_label: Type.Optional(Type.String()),
	weather_day_d: Type.Optional(Type.String()),
	checkpoint: Type.Optional(Type.String()),
	protocol_issue: Type.Optional(Type.String()),
	error: Type.Union([Type.String(), Type.Null()]),
	verdict: Type.Optional(Type.String()),
	baseline_column: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	scored_rows: Type.Optional(Type.Integer()),
	model_mae: Type.Optional(Type.Number()),
	baseline_mae: Type.Optional(Type.Number()),
	mae_delta: Type.Optional(Type.Number()),
	mae_delta_pct: Type.Optional(Type.Number()),
	mae_delta_ci95_low: Type.Optional(Type.Number()),
	mae_delta_ci95_high: Type.Optional(Type.Number()),
	mae_delta_ci_level_pct: Type.Optional(Type.Number()),
	significant: Type.Optional(Type.Boolean()),
};

const RunSummarySchema = Type.Object(RunSummaryFields);

const CreateTaskOutputSchema = Type.Object({
	...TaskSummaryFields,
	profile: Type.Object({
		rows: Type.Integer(),
		resolution: Type.String(),
		first_timestamp: Type.Union([Type.String(), Type.Null()]),
		last_timestamp: Type.Union([Type.String(), Type.Null()]),
		missing_pct: Type.Number(),
	}),
});

const UpdateTaskOutputSchema = Type.Object({
	...TaskSummaryFields,
	changed: Type.Array(Type.String()),
});

const RunForecastOutputSchema = Type.Object({
	experiment_id: Type.Integer(),
	status: Type.String(),
	name: Type.String(),
	info: Type.Array(PreflightIssueSchema),
});

const ForecastPipelineOutputSchema = Type.Object({
	stage: Type.String(),
	task_id: Type.Integer(),
	action_taken: Type.Boolean(),
	...RunSummaryFields,
	verdict: Type.String(),
	info: Type.Array(PreflightIssueSchema),
});

const ACTIVE_RUN_STATES = new Set(["queued", "pending", "running"]);
/** `ExperimentStatus` in the backend: queued | running | completed | failed | cancelled. */
const TERMINAL_RUN_STATES = new Set(["completed", "failed", "cancelled"]);
const MILESTONE_PARAM = Type.Union([Type.Literal("M1"), Type.Literal("M2"), Type.Literal("M3")], {
	description: "Run milestone whose gate the weather inputs and issue time must respect (M1 = 09:00 D-1)",
});

function abortableSleep(ms: number, signal?: AbortSignal): Promise<void> {
	return new Promise(resolve => {
		if (signal?.aborted) return resolve();
		const done = () => {
			clearTimeout(timer);
			signal?.removeEventListener("abort", done);
			resolve();
		};
		const timer = setTimeout(done, ms);
		signal?.addEventListener("abort", done, { once: true });
	});
}

type WaitResult =
	| { kind: "done"; run: ForecastRun }
	| { kind: "timeout" | "queued_too_long" | "aborted"; last: ForecastRun | undefined };

/** Post-check of a completed run against the dataset's nomination on the scored rows (§7.5, step 6). */
function postCheck(run: ForecastRun): { outcome: ToolEnvelope["outcome"]; verdict: string; hint: string; flat: Record<string, unknown> } {
	const baseline = run.baseline;
	if (!baseline) {
		return {
			outcome: "ok",
			verdict: "no_baseline",
			hint: "No nomination baseline for this run; do not claim it beats the nomination.",
			flat: { baseline_column: null },
		};
	}
	const [low, high] = baseline.mae_delta_ci95;
	const flat = {
		baseline_column: baseline.column,
		scored_rows: baseline.rows,
		model_mae: baseline.model_mae,
		baseline_mae: baseline.baseline_mae,
		mae_delta: baseline.mae_delta,
		// Relative change computed here so the model quotes it instead of deriving it; absent without a positive baseline.
		...(baseline.baseline_mae > 0 ? { mae_delta_pct: Math.round((1000 * baseline.mae_delta) / baseline.baseline_mae) / 10 } : {}),
		mae_delta_ci95_low: low,
		mae_delta_ci95_high: high,
		// The backend's bootstrap interval is 95 % (`baseline_comparison` in the engine's metrics.py).
		mae_delta_ci_level_pct: 95,
		significant: baseline.significant,
	};
	if (baseline.mae_delta < 0 && baseline.significant) {
		return { outcome: "ok", verdict: "better", hint: "Report the numbers from data only, with the interval and the scored rows.", flat };
	}
	if (baseline.mae_delta < 0) {
		return {
			outcome: "not_better_than_baseline",
			verdict: "not_significant",
			hint: "Lower MAE than the nomination, but the 95% interval crosses 0: say plainly the gain is not significant.",
			flat,
		};
	}
	return {
		outcome: "not_better_than_baseline",
		verdict: "worse",
		hint: "The model is not better than the nomination on the same rows. Say so; offer another model or 'auto' (at most 2 repair rounds, user approves each).",
		flat,
	};
}

function describeTask(task: ForecastTask) {
	const config = task.advanced_config;
	return {
		id: task.id,
		name: task.name,
		forecast_type: task.forecast_type,
		dataset_id: task.dataset_id,
		target_column: task.target_column,
		timestamp_column: task.timestamp_column,
		model_id: task.model_id,
		covariates: task.selected_covariates,
		horizon_hours: config.horizon_hours ?? 24,
		test_range: config.test_start ? `${config.test_start}..${config.test_end}` : null,
		auto_candidates: config.auto_candidates ?? null,
		profiled: task.eda_profile !== null,
		latest_experiment_id: task.latest_experiment_id,
	};
}

function describeRun(run: ForecastRun) {
	return {
		experiment_id: run.experiment_id,
		status: run.status,
		progress_pct: run.progress_pct,
		requested_model: run.model_id,
		model_used: run.chosen_model_id ?? run.model_id,
		fallback_reason: run.fallback_reason,
		primary_metric: run.primary_metric,
		metrics: run.metrics,
		horizon_hours: run.horizon_hours,
		issue_lead_hours: run.issue_lead_hours,
		validation_days: run.validation_days,
		test_range: run.test_start ? `${run.test_start}..${run.test_end}` : null,
		// Named when the model brings its own weather, so the answer can cite the source, gate and checkpoint.
		...(run.protocol
			? {
					weather_source: run.protocol.weather_source,
					weather_source_label: run.protocol.weather_source_label,
					weather_day_d: run.protocol.weather_day_d,
					checkpoint: run.protocol.checkpoint,
					protocol_issue: run.protocol.issue,
				}
			: {}),
		error: run.error_message,
	};
}

const RUN_UNITS = { horizon_hours: "h", issue_lead_hours: "h", validation_days: "d", progress_pct: "%" };
const BASELINE_UNITS = {
	scored_rows: "rows",
	model_mae: "target unit",
	baseline_mae: "target unit",
	mae_delta: "target unit",
	mae_delta_pct: "%",
	mae_delta_ci95_low: "target unit",
	mae_delta_ci95_high: "target unit",
	mae_delta_ci_level_pct: "%",
};

/** A run as `get_runs` lists it: a completed one also carries `postCheck`'s verdict and baseline fields, the same ones `forecast_pipeline` returns. */
function describeRunWithComparison(run: ForecastRun) {
	if (run.status !== "completed") return describeRun(run);
	const check = postCheck(run);
	return { ...describeRun(run), verdict: check.verdict, ...check.flat };
}

/** Backend refusals (4xx) are requests the model can fix; anything else failed. */
export function backendFailure(error: unknown): ToolEnvelope {
	if (error instanceof BackendError && error.status >= 400 && error.status < 500) {
		const data = { status: error.status, detail: error.detail };
		return error.status === 404
			? { outcome: "not_found", data, hint: "Nothing the user can see has this id. Look the id up or ask the user; do not retry it unchanged." }
			: { outcome: "refused", data, hint: "Fix the request; do not retry it unchanged." };
	}
	throw error;
}

/** Task fields stored under `advanced_config`; the model only sees flat parameters. */
const ADVANCED_FIELDS = new Set([
	"horizon_hours",
	"test_start",
	"test_end",
	"auto_candidates",
	"latitude",
	"longitude",
	"milestone",
	"timezone",
	"data_timezone",
	"issued_covariates",
	"weather_source",
	"model_params",
]);

/** Parameters shared by `create_forecast_task` and `update_forecast_task` (all optional on update). */
const SiteParams = {
	latitude: Type.Optional(Type.Number({ minimum: -90, maximum: 90, description: "Site latitude in degrees; there is no default site, pre-flight blocks without it" })),
	longitude: Type.Optional(Type.Number({ minimum: -180, maximum: 180, description: "Site longitude in degrees" })),
	milestone: Type.Optional(MILESTONE_PARAM),
	timezone: Type.Optional(Type.String({ description: "IANA zone of the site, e.g. Europe/Amsterdam; the milestone gate is a local clock time" })),
	data_timezone: Type.Optional(
		Type.String({ description: "IANA zone the dataset's timestamps are written in; needed when they carry no UTC offset" }),
	),
	weather_source: Type.Optional(
		Type.String({
			description:
				"Models that bring their own gate-safe weather only (see model_catalog.gate_safe_weather): which day-D weather forecast to use, one of its weather_sources (default: its default_weather_source)",
		}),
	),
	model_params: Type.Optional(
		Type.Record(Type.String(), Type.Union([Type.String(), Type.Number()]), {
			description: "Options of the chosen model, e.g. a checkpoint {lookback_hours, output_hours, weather_aggregation, seed}; only installed combinations run",
		}),
	),
	issued_covariates: Type.Optional(
		Type.Array(
			Type.Object({
				name: Type.String({ minLength: 1, description: "Selected covariate this forecast column feeds" }),
				column: Type.String({ minLength: 1, description: "Dataset column holding the forecast issued before the gate" }),
				lead_hours: Type.Number({ minimum: 0, description: "Hours before its valid time at which that forecast was published" }),
			}),
			{ description: "Weather inputs that were issued forecasts, not observed values (needed for milestone runs)" },
		),
	),
};

/** Split flat tool parameters into task columns and `advanced_config` keys; `issued_covariates` becomes the backend's name-keyed map. */
function splitTaskParams(params: Record<string, unknown>): { body: Record<string, unknown>; advanced: Record<string, unknown> } {
	const body: Record<string, unknown> = {};
	const advanced: Record<string, unknown> = {};
	for (const [key, value] of Object.entries(params)) {
		if (value === undefined || key === "task_id") continue;
		if (key === "issued_covariates") {
			advanced[key] = Object.fromEntries(
				(value as Array<{ name: string; column: string; lead_hours: number }>).map(({ name, column, lead_hours }) => [name, { column, lead_hours }]),
			);
		} else (ADVANCED_FIELDS.has(key) ? advanced : body)[key] = value;
	}
	return { body, advanced };
}

export function forecastTools(deps: ForecastToolDeps): EzcTool[] {
	const { backend } = deps;
	const pollMs = deps.pollMs ?? 5000;
	const sleep = deps.sleep ?? abortableSleep;
	const now = deps.now ?? (() => Date.now());
	const maxWaitMs = deps.pipelineMaxWaitMs ?? 900_000;
	const queuedTimeoutMs = deps.pipelineQueuedTimeoutMs ?? 120_000;

	/** Preflight as run_forecast and forecast_pipeline apply it: issues, and those still open. */
	async function gate(taskId: number, acknowledged: readonly string[], milestone: string | undefined, signal?: AbortSignal) {
		const task = await backend.getForecastTask(taskId, signal);
		const catalog = await backend.modelCatalog(task.forecast_type, signal);
		const issues = preflight({ task, profile: task.eda_profile, catalog, milestone, config: deps.preflight });
		return { issues, open: unresolved(issues, acknowledged) };
	}

	async function waitForRun(taskId: number, experimentId: number, signal?: AbortSignal): Promise<WaitResult> {
		const start = now();
		let last: ForecastRun | undefined;
		for (;;) {
			if (signal?.aborted) return { kind: "aborted", last };
			last = (await backend.listRuns(taskId, signal)).find(run => run.experiment_id === experimentId);
			if (last && TERMINAL_RUN_STATES.has(last.status)) return { kind: "done", run: last };
			const waited = now() - start;
			if ((!last || last.status === "queued" || last.status === "pending") && waited >= queuedTimeoutMs) {
				return { kind: "queued_too_long", last };
			}
			if (waited >= maxWaitMs) return { kind: "timeout", last };
			await sleep(pollMs, signal);
		}
	}

	const listDatasets = defineTool({
		name: "list_datasets",
		description: "List the user's datasets: id, name, category, row count, date range and up to 40 column names (no values).",
		parameters: Type.Object({}),
		outputSchema: Type.Array(DatasetSummarySchema),
		level: "read",
		replay: "safe",
		run: async (_params, signal) => {
			const datasets = await backend.listDatasets(signal);
			const data = datasets.map(dataset => {
				const meta = dataset.metadata_ ?? {};
				return {
					id: dataset.id,
					name: dataset.name,
					category: dataset.category,
					rows: dataset.row_count,
					column_count: meta.columns?.length ?? null,
					columns: meta.columns?.slice(0, 40) ?? null,
					first_date: meta.first_date ?? null,
					last_date: meta.last_date ?? null,
				};
			});
			return { outcome: "ok", data, units: { rows: "count" } };
		},
	});

	const listTasks = defineTool({
		name: "list_forecast_tasks",
		description: "List existing forecast tasks and their configuration.",
		parameters: Type.Object({}),
		outputSchema: Type.Array(TaskSummarySchema),
		level: "read",
		replay: "safe",
		run: async (_params, signal) => {
			const tasks = await backend.listForecastTasks(signal);
			return {
				outcome: "ok",
				data: tasks.map(describeTask),
				units: { horizon_hours: "h" },
				hint: `${tasks.length} tasks in total. Give this count; do not count the rows.`,
			};
		},
	});

	const modelCatalog = defineTool({
		name: "model_catalog",
		description: "Models for a forecast type: availability, required covariates, training period, step resolution and native horizon.",
		parameters: Type.Object({ forecast_type: ForecastTypeParam }),
		outputSchema: ModelCatalogOutputSchema,
		level: "read",
		replay: "safe",
		run: async (params, signal) => {
			const catalog = await backend.modelCatalog(params.forecast_type, signal);
			return {
				outcome: "ok",
				data: {
					auto_candidates: catalog.auto.candidates,
					models: catalog.models.map(model => ({
						id: model.id,
						name: model.name,
						available: model.available,
						unavailable_reason: model.unavailable_reason,
						required_covariates: model.required_covariates,
						training_period: model.training_period,
						resolution_minutes: model.resolution_minutes,
						native_horizon_steps: model.output_chunk_length,
						lookback_days: model.lookback?.default_days ?? null,
						// Present when the model supplies its own weather, issued before its gate: no weather covariates to select.
						...(model.gate_safe_weather ? { gate_safe_weather: model.gate_safe_weather } : {}),
					})),
				},
				units: { resolution_minutes: "min", native_horizon_steps: "steps", lookback_days: "d" },
			};
		},
	});

	const getRuns = defineTool({
		name: "get_runs",
		description:
			"Latest runs of a task (newest first): status, model actually used, fallback reason, metrics and, for finished runs, the comparison with the dataset's nomination on the scored rows (verdict, baseline_mae, mae_delta with its 95% interval, mae_delta_pct). Can wait for the newest run to finish. Answer questions about an earlier run from this; do not start a run to read a result.",
		parameters: Type.Object({
			task_id: Type.Integer(),
			wait_seconds: Type.Optional(Type.Integer({ minimum: 0, maximum: 900, description: "Seconds to wait for a running run" })),
		}),
		outputSchema: Type.Array(RunSummarySchema),
		level: "read",
		replay: "safe",
		run: async (params, signal) => {
			const until = Date.now() + (params.wait_seconds ?? 0) * 1000;
			let runs = await backend.listRuns(params.task_id, signal);
			while (runs.length > 0 && ACTIVE_RUN_STATES.has(runs[0]!.status) && Date.now() < until && !signal?.aborted) {
				await sleep(pollMs);
				runs = await backend.listRuns(params.task_id, signal);
			}
			const newest = runs[0];
			let hint: string | undefined;
			if (newest && ACTIVE_RUN_STATES.has(newest.status)) hint = "Still running; call again with wait_seconds.";
			else if (newest?.status === "completed") hint = postCheck(newest).hint;
			return {
				outcome: newest && newest.status === "failed" ? "failed" : "ok",
				data: runs.slice(0, 5).map(describeRunWithComparison),
				units: { ...RUN_UNITS, ...BASELINE_UNITS },
				hint,
			};
		},
	});

	const createTask = defineTool({
		name: "create_forecast_task",
		description: "Create a forecast task for a dataset and profile its data (the profile is what pre-flight checks). Needs user approval.",
		parameters: Type.Object({
			name: Type.String({ minLength: 1, maxLength: 255 }),
			forecast_type: ForecastTypeParam,
			dataset_id: Type.Integer(),
			target_column: Type.Optional(Type.String()),
			timestamp_column: Type.Optional(Type.String()),
			model_id: Type.Optional(Type.String({ description: "Catalog model id, or 'auto' for a validation tournament" })),
			selected_covariates: Type.Optional(Type.Array(Type.String())),
			horizon_hours: Type.Optional(Type.Integer({ minimum: 1, maximum: 336, description: "Forecast horizon in hours" })),
			test_start: Type.Optional(Type.String({ description: "YYYY-MM-DD; set together with test_end" })),
			test_end: Type.Optional(Type.String({ description: "YYYY-MM-DD, inclusive" })),
			auto_candidates: Type.Optional(Type.Array(Type.String(), { description: "Restrict the auto tournament" })),
			...SiteParams,
		}),
		outputSchema: CreateTaskOutputSchema,
		level: "write_task",
		replay: "never",
		run: async (params, signal) => {
			if ((params.test_start === undefined) !== (params.test_end === undefined)) {
				return { outcome: "refused", data: { field: "test_start/test_end" }, hint: "Give both test_start and test_end, or neither." };
			}
			const { body, advanced } = splitTaskParams(params);
			let created: ForecastTask;
			try {
				created = await backend.createForecastTask({ ...body, advanced_config: advanced }, signal);
			} catch (error) {
				return backendFailure(error);
			}
			// A new task has no EDA profile until this call, and pre-flight blocks an unprofiled task (`profile_missing`).
			let profile: EdaProfile;
			try {
				profile = await backend.profileForecastTask(created.id, signal);
			} catch (error) {
				// The task exists; keep its id so the model reports it instead of creating a second one.
				const failure = error instanceof BackendError ? { status: error.status, detail: error.detail } : { detail: error instanceof Error ? error.message : String(error) };
				return {
					outcome: "failed",
					data: { ...describeTask(created), stage: "profile", action_taken: true, profile_error: failure },
					units: { horizon_hours: "h" },
					hint: `Task ${created.id} was created but profiling its dataset failed, so run_forecast will block with profile_missing. Tell the user; do not create the task again.`,
				};
			}
			// The backend fills target and timestamp columns the task left empty from the profile.
			const task = {
				...created,
				eda_profile: profile,
				target_column: created.target_column ?? profile.target_column,
				timestamp_column: created.timestamp_column ?? profile.timestamp_column,
			};
			return {
				outcome: "ok",
				data: {
					...describeTask(task),
					profile: {
						rows: profile.row_count,
						resolution: profile.resolution,
						first_timestamp: profile.time_coverage.start,
						last_timestamp: profile.time_coverage.end,
						missing_pct: profile.missing_percentage,
					},
				},
				units: { horizon_hours: "h", rows: "count", missing_pct: "%" },
				hint: "Run a pre-flight via run_forecast when ready.",
			};
		},
	});

	const updateTask = defineTool({
		name: "update_forecast_task",
		description:
			"Change fields of an existing forecast task, e.g. to fix a pre-flight issue such as a missing site, timezone or issued_covariates. Only the fields you pass change; the others stay. Needs user approval. Confirm issues the user accepted for this task are cleared, so the next pre-flight asks again.",
		parameters: Type.Object({
			task_id: Type.Integer(),
			name: Type.Optional(Type.String({ minLength: 1, maxLength: 255 })),
			target_column: Type.Optional(Type.String()),
			timestamp_column: Type.Optional(Type.String()),
			model_id: Type.Optional(Type.String({ description: "Catalog model id, or 'auto' for a validation tournament" })),
			selected_covariates: Type.Optional(Type.Array(Type.String())),
			horizon_hours: Type.Optional(Type.Integer({ minimum: 1, maximum: 336, description: "Forecast horizon in hours" })),
			test_start: Type.Optional(Type.String({ description: "YYYY-MM-DD" })),
			test_end: Type.Optional(Type.String({ description: "YYYY-MM-DD, inclusive" })),
			auto_candidates: Type.Optional(Type.Array(Type.String(), { description: "Restrict the auto tournament" })),
			...SiteParams,
		}),
		outputSchema: UpdateTaskOutputSchema,
		level: "write_task",
		replay: "never",
		run: async (params, signal) => {
			const { body, advanced } = splitTaskParams(params);
			const changed = [...Object.keys(body), ...Object.keys(advanced)];
			if (changed.length === 0) {
				return { outcome: "refused", data: { field: "(none)" }, hint: "Give at least one field to change." };
			}
			try {
				const task = await backend.updateForecastTask(params.task_id, Object.keys(advanced).length > 0 ? { ...body, advanced_config: advanced } : body, signal);
				return {
					outcome: "ok",
					data: { ...describeTask(task), changed },
					units: { horizon_hours: "h" },
					hint: "Run run_forecast or forecast_pipeline again to re-check pre-flight.",
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	const runForecast = defineTool({
		name: "run_forecast",
		description:
			"Start a forecast run. Refused while pre-flight has a 'block' issue or a 'confirm' issue the user has not accepted: use ask_user with confirm_issue_ids to get the user's Accept; do not fill `acknowledged` yourself. Needs user approval.",
		parameters: Type.Object({
			task_id: Type.Integer(),
			acknowledged: Type.Optional(
				Type.Array(Type.String(), { description: "Set by the host from the user's Accept answers; anything you pass here is discarded" }),
			),
		}),
		outputSchema: RunForecastOutputSchema,
		level: "simulate",
		replay: "never",
		run: async (params, signal) => {
			try {
				const { issues, open } = await gate(params.task_id, params.acknowledged ?? [], undefined, signal);
				if (open.length > 0) {
					return {
						outcome: "blocked",
						data: { issues: open },
						hint: "Resolve the block issues. For the confirm issues call ask_user with their ids in confirm_issue_ids; only the user's Accept lifts them.",
					};
				}
				const started = await backend.runForecast(params.task_id, signal);
				return { outcome: "ok", data: { ...started, info: issues.filter(issue => issue.severity === "info") }, hint: "Use get_runs with wait_seconds to follow it." };
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	const pipeline = defineTool({
		name: "forecast_pipeline",
		description:
			"Skill: pre-flight, start the run, wait for it and compare it with the nomination baseline on the scored rows, all in code. Refused while pre-flight has a 'block' issue or a 'confirm' issue the user has not accepted: use ask_user with confirm_issue_ids to get the user's Accept; do not fill `acknowledged` yourself. Needs user approval (once for the whole pipeline).",
		parameters: Type.Object({
			task_id: Type.Integer(),
			milestone: Type.Optional(MILESTONE_PARAM),
			acknowledged: Type.Optional(
				Type.Array(Type.String(), { description: "Set by the host from the user's Accept answers; anything you pass here is discarded" }),
			),
		}),
		outputSchema: ForecastPipelineOutputSchema,
		level: "simulate",
		replay: "never",
		run: async (params, signal) => {
			try {
				const { issues, open } = await gate(params.task_id, params.acknowledged ?? [], params.milestone, signal);
				if (open.length > 0) {
					return {
						outcome: "blocked",
						data: { stage: "preflight", issues: open },
						hint: "Resolve the block issues. For the confirm issues call ask_user with their ids in confirm_issue_ids; only the user's Accept lifts them. Nothing was started.",
					};
				}
				const started = await backend.runForecast(params.task_id, signal);
				let waited: WaitResult;
				try {
					waited = await waitForRun(params.task_id, started.experiment_id, signal);
				} catch (error) {
					// The run exists on the server; say so instead of looking like a run that never started.
					const detail = error instanceof Error ? error.message : String(error);
					return {
						outcome: "failed",
						data: { stage: "wait", reason: "error", action_taken: true, experiment_id: started.experiment_id, error: detail },
						hint: "Polling failed but the run was started. Follow it with get_runs; do not start the pipeline again.",
					};
				}
				if (waited.kind !== "done") {
					const reason = {
						timeout: "The run was still running when the pipeline stopped waiting.",
						queued_too_long: "The run is still queued: no worker has picked it up.",
						aborted: "The pipeline was aborted while waiting; the run continues on the server.",
					}[waited.kind];
					return {
						outcome: "failed",
						data: {
							stage: "wait",
							reason: waited.kind,
							action_taken: true,
							experiment_id: started.experiment_id,
							status: waited.last?.status ?? started.status,
						},
						hint: `${reason} Follow it with get_runs; do not start the pipeline again.`,
					};
				}
				const run = waited.run;
				const common = { stage: "post_check", task_id: params.task_id, action_taken: true, ...describeRun(run) };
				const units = RUN_UNITS;
				if (run.status !== "completed") {
					return { outcome: "failed", data: { ...common, stage: "run" }, units, hint: "The run did not finish; read `error`, fix the cause or ask the user." };
				}
				const check = postCheck(run);
				return {
					outcome: check.outcome,
					data: { ...common, verdict: check.verdict, ...check.flat, info: issues.filter(issue => issue.severity === "info") },
					units: { ...RUN_UNITS, ...BASELINE_UNITS },
					hint: check.hint,
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	return [listDatasets, listTasks, modelCatalog, getRuns, createTask, updateTask, runForecast, pipeline];
}
