/**
 * In-memory `/api/v1` stand-in and builders for forecast tasks, runs, profiles
 * and catalogs. Used by the harness tests and by `ezc eval`, which runs every
 * case against a fresh instance ("fixture world", architecture §7.6) so the
 * numbers a model must quote are reproducible and nothing leaves the machine.
 *
 * Not a simulator of the engine: `POST /run` starts nothing; the run a world
 * wants the pipeline to see is supplied as `nextRun` (or preloaded in `runs`).
 */

import {
	JOB_KINDS,
	TERMINAL_JOB_STATUSES,
	type CatalogModel,
	type Dataset,
	type EdaProfile,
	type ExperimentRecord,
	type ForecastRun,
	type ForecastTask,
	type JobKind,
	type JobRecord,
	type ModelCatalog,
	type PaperSearchResult,
	type RegulationSearchResult,
} from "./backend.ts";

export const PROFILE: EdaProfile = {
	row_count: 35_040,
	resolution: "15m",
	duration: "365 days",
	time_coverage: { start: "2024-01-01T00:00:00Z", end: "2024-12-31T23:45:00Z", span_hours: 8760, tz_aware: true },
	missing_percentage: 1.5,
	target_column: "load_kw",
	timestamp_column: "timestamp",
};

export function catalogModel(overrides: Partial<CatalogModel> = {}): CatalogModel {
	return {
		id: "tft",
		name: "TFT",
		description: "temporal fusion transformer",
		available: true,
		unavailable_reason: null,
		supports_quantiles: true,
		lookback: { default_days: 7, min_days: 1, max_days: 30, editable: true },
		required_covariates: [],
		training_period: null,
		resolution_minutes: 15,
		output_chunk_length: 96,
		gate_safe_weather: null,
		...overrides,
	};
}

/** Innova M1 as the backend catalogs it: hourly steps, a 40 h window, and its own gate-safe weather. */
export function innovaM1Model(overrides: Partial<CatalogModel> = {}): CatalogModel {
	return catalogModel({
		id: "innova_m1_tide",
		name: "Innova M1 TiDE",
		description: "Innova portfolio day-ahead; brings its own gate-safe weather",
		supports_quantiles: false,
		lookback: { default_days: 4, min_days: 2, max_days: 10, editable: false },
		training_period: { start: "2024-01-01", end: "2024-12-31" },
		resolution_minutes: 60,
		output_chunk_length: 40,
		gate_safe_weather: {
			milestone: "M1",
			gate: "09:00 Europe/Amsterdam on D-1",
			timezone: "Europe/Amsterdam",
			description: "KNMI measured weather before the gate; ECMWF 18Z D-2 and ICON previous_day2 forecasts for day D.",
			weather_sources: [
				{ value: "mix", label: "mean of ECMWF 18Z D-2 and ICON 48 h" },
				{ value: "ec18", label: "ECMWF IFS 18Z D-2" },
				{ value: "d2icon", label: "ICON-Seamless previous_day2" },
			],
			default_weather_source: "mix",
		},
		...overrides,
	});
}

export function forecastTask(overrides: Partial<ForecastTask> = {}): ForecastTask {
	return {
		id: 7,
		workspace_id: 1,
		name: "Bengtsfors load",
		forecast_type: "electric_demand",
		dataset_id: 3,
		target_column: "load_kw",
		timestamp_column: "timestamp",
		selected_covariates: [],
		model_id: "tft",
		metrics: ["mae"],
		primary_metric: "mae",
		eda_profile: PROFILE,
		latest_experiment_id: null,
		updated_at: "2026-10-01T00:00:00Z",
		...overrides,
		// The default site is set, as preflight requires; override a key (null to unset) to test its absence.
		advanced_config: { horizon_hours: 24, latitude: 52.37, longitude: 4.89, ...overrides.advanced_config },
	};
}

export function forecastRun(overrides: Partial<ForecastRun> = {}): ForecastRun {
	return {
		experiment_id: 900,
		name: "run 1",
		status: "completed",
		progress_pct: 100,
		error_message: null,
		model_id: "tft",
		model_label: "TFT",
		chosen_model_id: "tft",
		fallback_reason: null,
		primary_metric: "mae",
		metrics: { mae: 4180.4, rmse: 5310.2 },
		horizon_hours: 40,
		issue_lead_hours: 15,
		validation_days: 30,
		test_start: "2025-01-01",
		test_end: "2025-01-30",
		baseline: {
			column: "Nominatie [kWh]",
			rows: 720,
			model_mae: 4180.4,
			baseline_mae: 4520.1,
			mae_delta: -339.7,
			mae_delta_ci95: [-561.3, -118.4],
			significant: true,
		},
		protocol: null,
		created_at: "2026-10-01T00:00:00Z",
		completed_at: "2026-10-01T00:05:00Z",
		...overrides,
	};
}

export interface RecordedRequest {
	method: string;
	path: string;
	authorization: string | null;
	body: unknown;
}

export function fixtureDataset(overrides: Partial<Dataset> = {}): Dataset {
	return {
		id: 3,
		name: "Bengtsfors substation",
		description: null,
		category: "load",
		row_count: 35_040,
		metadata_: { columns: ["timestamp", "load_kw"], first_date: "2024-01-01", last_date: "2024-12-31" },
		tags: [],
		created_at: "2026-01-01T00:00:00Z",
		...overrides,
	};
}

export function jobRecord(overrides: Partial<JobRecord> = {}): JobRecord {
	return {
		job_id: "job-1",
		celery_task_id: null,
		kind: "forecast",
		status: "queued",
		trigger: "api",
		user_id: 1,
		workspace_id: 1,
		target_id: null,
		schedule_id: null,
		name: null,
		progress_pct: 0,
		stage: "queued",
		message: null,
		retry_count: 0,
		parent_job_id: null,
		payload: {},
		created_at: "2026-10-01T00:00:00Z",
		updated_at: "2026-10-01T00:00:00Z",
		started_at: null,
		finished_at: null,
		result: null,
		error: null,
		...overrides,
	};
}

export interface FakeBackend {
	baseUrl: string;
	fetch: (input: string, init: RequestInit) => Promise<Response>;
	/** Every request, in order: tool-independent proof of what was (not) started. */
	requests: RecordedRequest[];
	datasets: Dataset[];
	tasks: ForecastTask[];
	catalog: ModelCatalog;
	/** Newest first, as `GET /runs` returns them. */
	runs: ForecastRun[];
	/**
	 * The run a `POST /run` starts: it is returned as the started experiment and put at the head of
	 * `runs`. Without one, `POST /run` answers experiment 900 and leaves `runs` as it is.
	 */
	nextRun?: ForecastRun;
	/**
	 * What `POST /forecast-tasks/{id}/profile` computes and stores. Like the real backend, a task has no profile until
	 * that call (creating one never profiles it); null makes the call fail with a 422.
	 */
	profile: EdaProfile | null;
	/** What `POST /regulation/search` returns; null makes it answer 503 like a backend without ragkit. */
	regulation: RegulationSearchResult | null;
	/** What `POST /library/references/search` returns; null makes it answer 503 like a backend without paper search. */
	papers: PaperSearchResult | null;
	/** Audit copy by session id, as the backend stores it. */
	audit: Map<string, Array<{ seq: number; entry: unknown }>>;
	/** Durable job records by job_id for `/jobs`, `/jobs/{id}`, `/jobs/{id}/cancel`. */
	jobs: Map<string, JobRecord>;
	/** Newest first, as `GET /experiments` returns them. */
	experiments: ExperimentRecord[];
}

/** In-memory `/api/v1` covering the endpoints the EMS tools call. */
export function fakeBackend(): FakeBackend {
	const baseUrl = "http://backend.test/api/v1";
	const jobByIdempotencyKey = new Map<string, string>();
	let nextJobNumber = 1;
	const state: FakeBackend = {
		baseUrl,
		requests: [],
		tasks: [],
		datasets: [fixtureDataset()],
		catalog: { models: [catalogModel()], auto: { candidates: ["tft"] } },
		runs: [],
		profile: PROFILE,
		regulation: { query: "", retriever: "hybrid+ce", articles: [], estimated_tokens: 0, answerable_score: null, answerable_threshold: null, answerable: null },
		papers: { query: "", retriever: "hybrid+ce", estimated_tokens: 0, papers: [], also_matched: [] },
		audit: new Map(),
		jobs: new Map(),
		experiments: [],
		fetch: async (input, init) => {
			const url = new URL(input);
			const path = url.pathname.slice("/api/v1".length);
			const method = init.method ?? "GET";
			const headers = new Headers(init.headers);
			const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
			state.requests.push({ method, path: path + url.search, authorization: headers.get("authorization"), body });
			const json = (status: number, payload: unknown) =>
				new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } });

			if (method === "GET" && path === "/datasets") return json(200, state.datasets);
			if (method === "GET" && path === "/forecast-tasks") return json(200, state.tasks);
			if (method === "GET" && path === "/experiments") return json(200, state.experiments.slice(0, Number(url.searchParams.get("limit") ?? 50)));
			const experimentMatch = /^\/experiments\/(\d+)$/.exec(path);
			if (method === "GET" && experimentMatch) {
				const experiment = state.experiments.find(e => e.id === Number(experimentMatch[1]));
				return experiment ? json(200, experiment) : json(404, { detail: "Experiment not found" });
			}
			if (method === "GET" && path === "/forecast-tasks/model-catalog") return json(200, state.catalog);
			if (method === "POST" && path === "/regulation/search") {
				if (!state.regulation) return json(503, { detail: "EU-law search is not available: ragkit is not installed" });
				return json(200, { ...state.regulation, query: body.query });
			}
			if (method === "POST" && path === "/library/references/search") {
				if (!state.papers) return json(503, { detail: "Paper search is not available: it is not installed" });
				return json(200, { ...state.papers, query: body.query });
			}
			if (method === "POST" && path === "/forecast-tasks") {
				const created = forecastTask({
					id: 100 + state.tasks.length,
					name: body.name,
					forecast_type: body.forecast_type,
					dataset_id: body.dataset_id,
					target_column: body.target_column ?? null,
					timestamp_column: body.timestamp_column ?? null,
					model_id: body.model_id ?? "auto",
					eda_profile: null,
				});
				// As posted: the builder's default site must not make a task look configured.
				created.advanced_config = body.advanced_config ?? {};
				state.tasks.push(created);
				return json(201, created);
			}
			const taskMatch = /^\/forecast-tasks\/(\d+)(\/run|\/runs|\/profile)?$/.exec(path);
			if (taskMatch) {
				const task = state.tasks.find(t => t.id === Number(taskMatch[1]));
				if (!task) return json(404, { detail: "Forecast task not found" });
				if (method === "GET" && !taskMatch[2]) return json(200, task);
				if (method === "PATCH" && !taskMatch[2]) {
					// The backend merges `advanced_config` key by key and replaces every other field.
					const { advanced_config: advanced, ...fields } = body;
					Object.assign(task, fields);
					if (advanced) task.advanced_config = { ...task.advanced_config, ...advanced };
					return json(200, task);
				}
				if (method === "POST" && taskMatch[2] === "/run") {
					const started = state.nextRun;
					if (!started) return json(202, { experiment_id: 900, status: "queued", name: "run 1" });
					state.runs.unshift(started);
					return json(202, { experiment_id: started.experiment_id, status: "queued", name: started.name });
				}
				if (method === "GET" && taskMatch[2] === "/runs") return json(200, state.runs);
				if (method === "POST" && taskMatch[2] === "/profile") {
					if (!state.profile) return json(422, { detail: "Cannot profile without a selected dataset or historical source" });
					// As the backend: store the profile and fill the columns the task left empty from it.
					task.eda_profile = state.profile;
					task.target_column ??= state.profile.target_column;
					task.timestamp_column ??= state.profile.timestamp_column;
					return json(200, state.profile);
				}
			}
			const auditMatch = /^\/agent\/sessions\/([^/]+)(\/entries)?$/.exec(path);
			if (auditMatch) {
				const sessionId = decodeURIComponent(auditMatch[1]!);
				const stored = state.audit.get(sessionId);
				if (method === "GET" && !auditMatch[2]) {
					if (!stored) return json(404, { detail: "Session not found" });
					return json(200, { session_id: sessionId, last_seq: Math.max(...stored.map(e => e.seq)), entry_count: stored.length });
				}
				if (method === "POST" && auditMatch[2]) {
					const rows = state.audit.get(sessionId) ?? [];
					state.audit.set(sessionId, rows);
					let accepted = 0;
					for (const row of body.entries as Array<{ seq: number; entry: unknown }>) {
						if (rows.some(r => r.seq === row.seq)) continue;
						rows.push(row);
						accepted += 1;
					}
					return json(200, {
						accepted,
						duplicates: body.entries.length - accepted,
						divergent: [],
						last_seq: Math.max(...rows.map(e => e.seq)),
					});
				}
			}
			if (method === "POST" && path === "/jobs") {
				const kind = body?.kind as JobKind | undefined;
				if (!kind || !(JOB_KINDS as readonly string[]).includes(kind)) {
					return json(422, { detail: `Invalid job kind: ${String(kind)}` });
				}
				const payload =
					body?.payload && typeof body.payload === "object" && !Array.isArray(body.payload)
						? (body.payload as Record<string, unknown>)
						: {};
				const idempotencyKey =
					typeof payload.idempotency_key === "string"
						? payload.idempotency_key
						: typeof body?.idempotency_key === "string"
							? body.idempotency_key
							: undefined;
				if (idempotencyKey) {
					const existingId = jobByIdempotencyKey.get(idempotencyKey);
					const existing = existingId ? state.jobs.get(existingId) : undefined;
					if (existing) return json(202, existing);
				}
				const id = `job-${nextJobNumber++}`;
				const created = jobRecord({
					job_id: id,
					kind,
					workspace_id: typeof body?.workspace_id === "number" ? body.workspace_id : 1,
					target_id: typeof body?.target_id === "number" ? body.target_id : null,
					schedule_id: typeof body?.schedule_id === "number" ? body.schedule_id : null,
					trigger: typeof body?.trigger === "string" ? body.trigger : "api",
					name: typeof body?.name === "string" ? body.name : null,
					payload,
				});
				state.jobs.set(id, created);
				if (idempotencyKey) jobByIdempotencyKey.set(idempotencyKey, id);
				return json(202, created);
			}
			const jobMatch = /^\/jobs\/([^/]+)(\/cancel)?$/.exec(path);
			if (jobMatch) {
				const jobId = decodeURIComponent(jobMatch[1]!);
				const job = state.jobs.get(jobId);
				if (!job) return json(404, { detail: "Job not found" });
				if (method === "GET" && !jobMatch[2]) return json(200, job);
				if (method === "POST" && jobMatch[2] === "/cancel") {
					if (TERMINAL_JOB_STATUSES.has(job.status)) {
						return json(200, {
							job_id: job.job_id,
							status: job.status,
							cancelled: false,
							already_terminal: true,
							message: `Job is already in terminal state '${job.status}'.`,
						});
					}
					if (job.status === "queued" || job.status === "pending") {
						job.status = "cancelled";
						job.stage = "cancelled";
						job.updated_at = "2026-10-01T00:01:00Z";
						job.finished_at = "2026-10-01T00:01:00Z";
						return json(200, {
							job_id: job.job_id,
							status: "cancelled",
							cancelled: true,
							already_terminal: false,
							message: "Queued job revoked and cancelled.",
						});
					}
					job.status = "cancel_requested";
					job.stage = "cancel_requested";
					job.updated_at = "2026-10-01T00:01:00Z";
					return json(200, {
						job_id: job.job_id,
						status: "cancel_requested",
						cancelled: false,
						already_terminal: false,
						message: "Cancellation requested; running job will stop at next checkpoint.",
					});
				}
			}
			return json(404, { detail: `no route ${method} ${path}` });
		},
	};
	return state;
}
