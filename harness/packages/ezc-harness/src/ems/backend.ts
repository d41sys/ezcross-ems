/**
 * REST client for the ezcross-ems FastAPI backend (`/api/v1`).
 *
 * Rewritten for @ezcross/ezc-harness from the Pi-based prototype's backend
 * client. Calls carry the user's bearer token, so the backend's ownership and
 * workspace checks apply; the harness never reads the database.
 */

import { type TSchema, Type } from "@sinclair/typebox";
import { Value } from "@sinclair/typebox/value";

export type ForecastType = "electric_demand" | "pv_generation" | "market_price" | "heat_demand";
export const FORECAST_TYPES: readonly ForecastType[] = ["electric_demand", "pv_generation", "market_price", "heat_demand"];

export type JobKind = "simulation" | "forecast" | "optimization" | "experiment" | "environment_run" | "scheduled";
export const JOB_KINDS: readonly JobKind[] = ["simulation", "forecast", "optimization", "experiment", "environment_run", "scheduled"];

export type JobTrigger = "api" | "schedule" | "retry";

export type JobStatus = "queued" | "pending" | "running" | "completed" | "failed" | "cancel_requested" | "cancelled";
export const JOB_STATUSES: readonly JobStatus[] = ["queued", "pending", "running", "completed", "failed", "cancel_requested", "cancelled"];
export const TERMINAL_JOB_STATUSES: ReadonlySet<JobStatus> = new Set(["completed", "failed", "cancelled"]);

export interface StartJobInput {
	kind: JobKind;
	workspace_id?: number;
	target_id?: number;
	schedule_id?: number;
	trigger?: JobTrigger;
	name?: string;
	environment_id?: number;
	strategy_id?: number;
	params?: Record<string, unknown>;
	payload?: Record<string, unknown>;
	idempotency_key?: string;
}

export interface JobRecord {
	job_id: string;
	celery_task_id?: string | null;
	kind: JobKind;
	status: JobStatus;
	trigger?: string | null;
	user_id?: number | null;
	workspace_id?: number | null;
	target_id?: number | null;
	schedule_id?: number | null;
	name?: string | null;
	progress_pct: number | null;
	stage: string | null;
	message?: string | null;
	retry_count?: number | null;
	parent_job_id?: string | null;
	payload?: Record<string, unknown> | null;
	created_at: string;
	updated_at?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
	completed_at?: string | null;
	cancellable?: boolean;
	poll_after_ms?: number | null;
	result?: Record<string, unknown> | null;
	error?: string | null;
}

export interface JobCancelResult {
	job_id: string;
	status: JobStatus;
	cancelled: boolean;
	already_terminal?: boolean;
	message: string;
	running_children?: number | null;
}

export interface Dataset {
	id: number;
	name: string;
	description: string | null;
	category: string;
	row_count: number | null;
	metadata_: { columns?: string[]; first_date?: string; last_date?: string } | null;
	tags: string[];
	created_at: string;
}

export interface EdaProfile {
	row_count: number;
	/** "15m" | "30m" | "1h" | "1d" | "<n>m" | "<n>h" | "unknown" */
	resolution: string;
	duration: string;
	/** `tz_aware`: every source timestamp carried a UTC offset (start/end are UTC-normalised either way); absent in profiles stored before the field existed, null when nothing parsed. */
	time_coverage: { start: string | null; end: string | null; span_hours: number; tz_aware?: boolean | null };
	missing_percentage: number;
	target_column: string | null;
	timestamp_column: string | null;
	numeric_columns?: string[];
	detected_seasonality?: unknown[];
	quality?: { missing_values: number; duplicates: number; gaps: number; outliers: number };
}

export interface ForecastTask {
	id: number;
	workspace_id: number | null;
	name: string;
	forecast_type: ForecastType;
	dataset_id: number | null;
	target_column: string | null;
	timestamp_column: string | null;
	selected_covariates: string[];
	model_id: string;
	metrics: string[];
	primary_metric: string | null;
	advanced_config: Record<string, unknown>;
	eda_profile: EdaProfile | null;
	latest_experiment_id: number | null;
	updated_at: string;
}

/**
 * A model that brings its own weather, every member issued before the model's gate (`ForecastGateSafeWeather`
 * in the backend). The task selects no weather covariates for it; the gate is part of the model.
 */
export interface GateSafeWeather {
	/** Milestone whose gate the model implements (`M1`). */
	milestone: string;
	/** Human-readable gate, e.g. `09:00 Europe/Amsterdam on D-1`. */
	gate: string;
	timezone: string;
	description: string;
	weather_sources: Array<{ value: string; label: string }>;
	default_weather_source: string | null;
}

export interface CatalogModel {
	id: string;
	name: string;
	description: string;
	available: boolean;
	unavailable_reason: string | null;
	supports_quantiles: boolean;
	lookback: { default_days: number | null; min_days: number; max_days: number; editable: boolean } | null;
	required_covariates: string[];
	training_period: { start: string; end: string } | null;
	resolution_minutes: number | null;
	output_chunk_length: number | null;
	/** Set when the model supplies its own gate-safe weather; null for models fed by task covariates. */
	gate_safe_weather: GateSafeWeather | null;
}

export interface ModelCatalog {
	models: CatalogModel[];
	auto: { candidates: string[] };
}

/** Run vs the dataset's nomination on identical scored rows (`ForecastBaselineSummary` in the backend). */
export interface RunBaseline {
	/** Dataset column holding the nomination (e.g. `Nominatie [kWh]`). */
	column: string | null;
	/** Scored rows that have a baseline value. */
	rows: number;
	model_mae: number;
	baseline_mae: number;
	/** Model minus baseline; negative means the model is better. */
	mae_delta: number;
	/** 95 % moving-block bootstrap interval of `mae_delta`. */
	mae_delta_ci95: [number, number];
	/** True when the interval excludes zero. */
	significant: boolean;
}

/** What a protocol-bound run used (`ForecastRunProtocol` in the backend): its issue gate, weather source and checkpoint. */
export interface RunProtocol {
	issue: string;
	weather_source: string;
	weather_source_label: string;
	weather_day_d: string;
	weather_lookback: string;
	gate_safe_weather: string;
	checkpoint: string;
	model: string;
}

export interface ForecastRun {
	experiment_id: number;
	name: string;
	status: string;
	progress_pct: number | null;
	error_message: string | null;
	model_id: string;
	model_label: string;
	chosen_model_id: string | null;
	fallback_reason: string | null;
	primary_metric: string | null;
	metrics: Record<string, number> | null;
	horizon_hours: number | null;
	/** Hours before day D 00:00 at which each forecast is issued (horizon - 25). */
	issue_lead_hours: number | null;
	validation_days: number | null;
	test_start: string | null;
	test_end: string | null;
	baseline: RunBaseline | null;
	/** Set for runs of a model that brings its own gate-safe weather; null otherwise. */
	protocol: RunProtocol | null;
	created_at: string;
	completed_at: string | null;
}

/** One run of `GET /experiments` (its `results` without the time series) or `GET /experiments/{id}` (complete). */
export interface ExperimentRecord {
	id: number;
	name: string;
	/** `optimisation` or `forecasting`. */
	service: string;
	engine_id: string;
	status: string;
	error_message: string | null;
	/** Null until the run stored something. Its shape depends on the engine, so readers check every field. */
	results: Record<string, unknown> | null;
	metalearn_config: Record<string, unknown> | null;
	created_at: string;
	completed_at: string | null;
}

export interface RunStarted {
	experiment_id: number;
	status: string;
	name: string;
}

/** One EU-law article as `POST /regulation/search` returns it (ragkit `SearchResult.articles`). */
export interface RegulationArticle {
	id: string;
	act: string;
	celex: string;
	article: string;
	heading: string;
	text: string;
	rank: number;
	url: string;
	/** Version of the EU corpus the article text comes from. */
	version: string;
}

export interface RegulationSearchResult {
	query: string;
	/** `hybrid+ce`, or `bm25` when the backend fell back. */
	retriever: string;
	articles: RegulationArticle[];
	estimated_tokens: number;
	/** Reader score on the top chunks; null when the backend did not compute it. */
	answerable_score: number | null;
	/** Measured threshold of the retriever that ran; null where none was measured (e.g. `bm25`). */
	answerable_threshold: number | null;
	/** `score >= threshold`: false means the corpus likely does not answer the query; null when there is no threshold. */
	answerable: boolean | null;
}

/** One paper as `POST /library/references/search` returns it. `text` is the whole paper or its best-matching part. */
export interface PaperHit {
	reference_id: number;
	workspace_id: number;
	title: string;
	authors: string | null;
	year: number | null;
	doi: string | null;
	url: string | null;
	/** Page range the text covers, e.g. `1-12`. */
	pages: string | null;
	text: string;
}

/** A paper that matched but did not fit the token budget (no text): search inside it with `reference_id`. */
export interface PaperMatch {
	reference_id: number;
	workspace_id: number;
	title: string;
	authors: string | null;
	year: number | null;
	/** Pages of its best-matching part. */
	pages: string | null;
}

export interface PaperSearchResult {
	query: string;
	/** `hybrid+ce`; null when no retriever ran (nothing searchable). */
	retriever: string | null;
	estimated_tokens: number;
	/** In rank order; empty when the library holds no searchable file (PDF, .md, .txt). */
	papers: PaperHit[];
	/** Best first; empty when everything that matched fit, or with `reference_id`. */
	also_matched: PaperMatch[];
}

export class BackendError extends Error {
	constructor(
		readonly status: number,
		readonly detail: string,
	) {
		super(`backend ${status}: ${detail}`);
		this.name = "BackendError";
	}
}

export class BackendPayloadError extends Error {
	constructor(
		readonly endpoint: string,
		readonly issues: readonly string[],
	) {
		super(`Invalid backend payload from ${endpoint}: ${issues.join("; ")}`);
		this.name = "BackendPayloadError";
	}
}

const JobKindWireSchema = Type.Union(JOB_KINDS.map(value => Type.Literal(value)));
const JobStatusWireSchema = Type.Union(JOB_STATUSES.map(value => Type.Literal(value)));

const JobRecordWireSchema = Type.Object({
	job_id: Type.String({ minLength: 1 }),
	celery_task_id: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	kind: JobKindWireSchema,
	status: JobStatusWireSchema,
	trigger: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	user_id: Type.Optional(Type.Union([Type.Integer(), Type.Null()])),
	workspace_id: Type.Optional(Type.Union([Type.Integer(), Type.Null()])),
	target_id: Type.Optional(Type.Union([Type.Integer(), Type.Null()])),
	schedule_id: Type.Optional(Type.Union([Type.Integer(), Type.Null()])),
	name: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	progress_pct: Type.Union([Type.Number({ minimum: 0, maximum: 100 }), Type.Null()]),
	stage: Type.Union([Type.String(), Type.Null()]),
	message: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	retry_count: Type.Optional(Type.Union([Type.Integer({ minimum: 0 }), Type.Null()])),
	parent_job_id: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	payload: Type.Optional(Type.Union([Type.Record(Type.String(), Type.Unknown()), Type.Null()])),
	created_at: Type.String({ minLength: 1 }),
	updated_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	started_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	finished_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	completed_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	cancellable: Type.Optional(Type.Boolean()),
	poll_after_ms: Type.Optional(Type.Union([Type.Integer({ minimum: 0 }), Type.Null()])),
	result: Type.Optional(Type.Union([Type.Record(Type.String(), Type.Unknown()), Type.Null()])),
	error: Type.Optional(Type.Union([Type.String(), Type.Null()])),
});

const JobCancelResultWireSchema = Type.Object({
	job_id: Type.String({ minLength: 1 }),
	status: JobStatusWireSchema,
	cancelled: Type.Boolean(),
	already_terminal: Type.Optional(Type.Boolean()),
	message: Type.String(),
	running_children: Type.Optional(Type.Union([Type.Integer({ minimum: 0 }), Type.Null()])),
});

function parsePayload<T>(endpoint: string, schema: TSchema, payload: unknown): T {
	if (Value.Check(schema, payload)) return payload as T;
	const issues = [...Value.Errors(schema, payload)].map(err => `${err.path || "/"}: ${err.message}`);
	throw new BackendPayloadError(endpoint, issues.length > 0 ? issues : ["payload did not match schema"]);
}

/** `POST /agent/sessions/{id}/entries` result. */
export interface AppendEntriesResult {
	accepted: number;
	duplicates: number;
	divergent: number[];
	last_seq: number;
}

/** `GET /agent/sessions/{id}`; a 404 (`BackendError`) means nothing is stored yet. */
export interface SessionSummary {
	session_id: string;
	started_at: string;
	entry_count: number;
	last_seq: number;
	last_entry_at: string;
	last_outcome: { seq: number; entry_ts: string; data?: unknown } | null;
}

export interface BackendClientOptions {
	/** e.g. `http://localhost:8000/api/v1` */
	baseUrl: string;
	/** A getter is read on every request, so a refreshed JWT is picked up without rebuilding the client. */
	token: string | (() => string);
	/** Sent as `X-EZC-Server-Secret` on audit appends so the backend marks them `origin: server`. */
	serverSecret?: string;
	fetch?: (input: string, init: RequestInit) => Promise<Response>;
}

export interface BackendClient {
	listDatasets(signal?: AbortSignal): Promise<Dataset[]>;
	listForecastTasks(signal?: AbortSignal): Promise<ForecastTask[]>;
	getForecastTask(taskId: number, signal?: AbortSignal): Promise<ForecastTask>;
	createForecastTask(body: Record<string, unknown>, signal?: AbortSignal): Promise<ForecastTask>;
	/** `PATCH /forecast-tasks/{id}`: fields replace, `advanced_config` merges key by key. */
	updateForecastTask(taskId: number, body: Record<string, unknown>, signal?: AbortSignal): Promise<ForecastTask>;
	/**
	 * `POST /forecast-tasks/{id}/profile`: compute and store the EDA profile of the task's dataset (the backend also
	 * fills the task's target and timestamp columns when they were left empty). A task has none until this is called.
	 */
	profileForecastTask(taskId: number, signal?: AbortSignal): Promise<EdaProfile>;
	modelCatalog(forecastType: ForecastType, signal?: AbortSignal): Promise<ModelCatalog>;
	runForecast(taskId: number, signal?: AbortSignal): Promise<RunStarted>;
	listRuns(taskId: number, signal?: AbortSignal): Promise<ForecastRun[]>;
	/** `GET /experiments`: the user's runs, newest first; at most 200. */
	listExperiments(limit: number, signal?: AbortSignal): Promise<ExperimentRecord[]>;
	getExperiment(experimentId: number, signal?: AbortSignal): Promise<ExperimentRecord>;
	/** `POST /regulation/search`: EU-law articles that match the query (retrieval only). */
	searchRegulation(body: { query: string; max_tokens?: number }, signal?: AbortSignal): Promise<RegulationSearchResult>;
	/** `POST /library/references/search`: papers in the user's workspace libraries that match the query (retrieval only). */
	searchPapers(
		body: { query: string; compare?: boolean; max_tokens?: number; workspace_id?: number; reference_id?: number },
		signal?: AbortSignal,
	): Promise<PaperSearchResult>;
	appendSessionEntries(
		sessionId: string,
		body: { entries: Array<{ seq: number; entry: unknown }> },
		signal?: AbortSignal,
	): Promise<AppendEntriesResult>;
	getSessionSummary(sessionId: string, signal?: AbortSignal): Promise<SessionSummary>;
	/** `POST /jobs`: start an asynchronous backend job and return its durable handle. */
	startJob(input: StartJobInput, signal?: AbortSignal): Promise<JobRecord>;
	/** `GET /jobs/{id}`: poll current status, progress, result or error for a job. */
	getJobStatus(jobId: string, signal?: AbortSignal): Promise<JobRecord>;
	/** `POST /jobs/{id}/cancel`: request cooperative cancellation of a job. */
	cancelJob(jobId: string, reason?: string, signal?: AbortSignal): Promise<JobCancelResult>;
}

/** Pull a readable message out of a FastAPI error body (`{detail: ...}`) or plain text. */
async function errorDetail(response: Response): Promise<string> {
	const raw = await response.text();
	let detail: unknown;
	try {
		detail = (JSON.parse(raw) as { detail?: unknown }).detail;
	} catch {
		detail = undefined;
	}
	if (typeof detail === "string") return detail;
	if (detail !== undefined) return JSON.stringify(detail).slice(0, 500);
	return raw.slice(0, 500) || response.statusText;
}

export function createBackendClient(options: BackendClientOptions): BackendClient {
	const base = options.baseUrl.replace(/\/+$/, "");
	const send = options.fetch ?? ((input, init) => fetch(input, init));

	async function call<T>(
		method: "GET" | "POST" | "PATCH",
		path: string,
		signal?: AbortSignal,
		body?: unknown,
		extraHeaders?: Record<string, string>,
	): Promise<T> {
		const token = typeof options.token === "function" ? options.token() : options.token;
		const headers: Record<string, string> = { authorization: `Bearer ${token}`, ...extraHeaders };
		if (body !== undefined) headers["content-type"] = "application/json";
		const response = await send(base + path, {
			method,
			headers,
			body: body === undefined ? undefined : JSON.stringify(body),
			signal,
		});
		if (!response.ok) throw new BackendError(response.status, await errorDetail(response));
		return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
	}

	return {
		listDatasets: signal => call("GET", "/datasets", signal),
		listForecastTasks: signal => call("GET", "/forecast-tasks", signal),
		getForecastTask: (taskId, signal) => call("GET", `/forecast-tasks/${taskId}`, signal),
		createForecastTask: (body, signal) => call("POST", "/forecast-tasks", signal, body),
		updateForecastTask: (taskId, body, signal) => call("PATCH", `/forecast-tasks/${taskId}`, signal, body),
		profileForecastTask: (taskId, signal) => call("POST", `/forecast-tasks/${taskId}/profile`, signal, {}),
		modelCatalog: (forecastType, signal) =>
			call("GET", `/forecast-tasks/model-catalog?forecast_type=${encodeURIComponent(forecastType)}`, signal),
		runForecast: (taskId, signal) => call("POST", `/forecast-tasks/${taskId}/run`, signal),
		listRuns: (taskId, signal) => call("GET", `/forecast-tasks/${taskId}/runs`, signal),
		listExperiments: (limit, signal) => call("GET", `/experiments?limit=${limit}`, signal),
		getExperiment: (experimentId, signal) => call("GET", `/experiments/${experimentId}`, signal),
		searchRegulation: (body, signal) => call("POST", "/regulation/search", signal, body),
		searchPapers: (body, signal) => call("POST", "/library/references/search", signal, body),
		appendSessionEntries: (sessionId, body, signal) =>
			call(
				"POST",
				`/agent/sessions/${encodeURIComponent(sessionId)}/entries`,
				signal,
				body,
				options.serverSecret ? { "x-ezc-server-secret": options.serverSecret } : undefined,
			),
		getSessionSummary: (sessionId, signal) => call("GET", `/agent/sessions/${encodeURIComponent(sessionId)}`, signal),
		startJob: async (input, signal) => {
			const wirePayload: Record<string, unknown> = {
				...(input.payload ?? {}),
				...(input.params ?? {}),
				...(input.environment_id !== undefined ? { environment_id: input.environment_id } : {}),
				...(input.strategy_id !== undefined ? { strategy_id: input.strategy_id } : {}),
				...(input.idempotency_key !== undefined ? { idempotency_key: input.idempotency_key } : {}),
			};
			const body: Record<string, unknown> = {
				kind: input.kind,
				...(input.workspace_id !== undefined ? { workspace_id: input.workspace_id } : {}),
				...(input.target_id !== undefined ? { target_id: input.target_id } : {}),
				...(input.schedule_id !== undefined ? { schedule_id: input.schedule_id } : {}),
				...(input.trigger !== undefined ? { trigger: input.trigger } : {}),
				...(input.name !== undefined ? { name: input.name } : {}),
				payload: wirePayload,
			};
			const payload = await call<unknown>("POST", "/jobs", signal, body);
			return parsePayload<JobRecord>("POST /jobs", JobRecordWireSchema, payload);
		},
		getJobStatus: async (jobId, signal) => {
			const encoded = encodeURIComponent(jobId);
			const payload = await call<unknown>("GET", `/jobs/${encoded}`, signal);
			return parsePayload<JobRecord>(`GET /jobs/${encoded}`, JobRecordWireSchema, payload);
		},
		cancelJob: async (jobId, reason, signal) => {
			const encoded = encodeURIComponent(jobId);
			const body = reason !== undefined ? { reason } : {};
			const payload = await call<unknown>("POST", `/jobs/${encoded}/cancel`, signal, body);
			return parsePayload<JobCancelResult>(`POST /jobs/${encoded}/cancel`, JobCancelResultWireSchema, payload);
		},
	};
}
