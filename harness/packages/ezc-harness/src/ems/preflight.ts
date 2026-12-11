/**
 * Forecast pre-flight rules (architecture §7.3). Pure function: task + profile
 * + model catalog (+ milestone and forbidden-input config) in, issues out.
 *
 * EMS-specific (no omp counterpart); rewritten for @ezcross/ezc-harness from the
 * Pi-based prototype's rules. `block` issues refuse `run_forecast` /
 * `forecast_pipeline`; `confirm` issues need the user's acknowledgement; `info`
 * issues are reported only. Every issue names the field it was derived from,
 * so the decision can be audited.
 *
 * Field names are the backend's: `advanced_config.{latitude, longitude,
 * horizon_hours, lookback_days, issued_covariates, timezone, data_timezone}`
 * (`forecast_task_service.py`), `profile.time_coverage`, catalog `lookback`.
 * `advanced_config.milestone` is the harness's own key (the backend ignores
 * unknown `advanced_config` keys).
 */

import type { EzcTool } from "../tool.ts";
import type { CatalogModel, EdaProfile, ForecastTask, GateSafeWeather, ModelCatalog } from "./backend.ts";
import { computeToolManifest, diffToolManifests, type ToolManifest } from "./tool-manifest.ts";

export type Severity = "block" | "confirm" | "info";

export interface PreflightIssue {
	id: string;
	severity: Severity;
	message: string;
	source: string;
}

/** Run milestone of the Innova protocol (OVERVIEW.md §0, via research doc §4.3). */
export type MilestoneId = "M1" | "M2" | "M3";

export interface Milestone {
	id: string;
	/** Human-readable gate, for messages. */
	gate: string;
	/** Hours before day D 00:00 at which the forecast must be issued, at the latest. */
	gateLeadHours: number;
}

/**
 * M1 submits 09:00 D-1 (15 h before D 00:00, i.e. the 40 h protocol horizon);
 * M3 is the intraday 00:00 D run. M2 is "later on D-1" without a fixed time in
 * the source, so 12:00 D-1 is our assumption [INFERENCE]; override via `config.milestones`.
 */
export const MILESTONES: Readonly<Record<MilestoneId, Milestone>> = {
	M1: { id: "M1", gate: "09:00 on D-1", gateLeadHours: 15 },
	M2: { id: "M2", gate: "12:00 on D-1", gateLeadHours: 12 },
	M3: { id: "M3", gate: "00:00 on D", gateLeadHours: 0 },
};

/** Lowercase substrings; a covariate containing one is a scoring reference, never an input. */
export const DEFAULT_FORBIDDEN_INPUTS: readonly string[] = ["nominatie", "onbalans"];

/**
 * Mirrors `ISSUE_REFERENCE_HOURS` in `issue_windows.py`: a forecast issued at D 00:00 covers D plus 1 h.
 * Gate leads and this constant are elapsed hours, not clock hours; EU DST changes never fall between
 * D-1 09:00 and D 00:00 (they happen at 02:00-03:00 on the Sunday itself), so the 15 h lead holds on
 * DST days too.
 */
export const ISSUE_REFERENCE_HOURS = 25;

/** Computed by the engine from timestamps (`CALENDAR_COVARIATES`), so known for any future time. */
const CALENDAR_COVARIATES = new Set(["hour", "weekday", "holiday", "solar_elevation"]);

export interface PreflightConfig {
	forbiddenInputs?: readonly string[];
	milestones?: Readonly<Record<string, Milestone>>;
}

export interface PreflightInput {
	task: ForecastTask;
	profile: EdaProfile | null;
	catalog: ModelCatalog;
	/** Milestone to validate against; falls back to `task.advanced_config.milestone`. No milestone, no milestone rules. */
	milestone?: string;
	config?: PreflightConfig;
}

/** Dataset columns containing this are the baseline (`_BASELINE_MARKER` in the engine's workflow.py). */
const BASELINE_MARKER = "nominatie";

const UNIT_MINUTES: Record<string, number> = { m: 1, h: 60, d: 1440 };

/** "15m" → 15, "1h" → 60, "1d" → 1440; anything else → null. */
export function resolutionMinutes(label: string | undefined | null): number | null {
	const match = label ? /^(\d+)([mhd])$/.exec(label) : null;
	return match ? Number(match[1]) * UNIT_MINUTES[match[2]!]! : null;
}

/** Horizon in hours, defaulting to a day and clamped to two weeks. */
export function horizonHours(task: ForecastTask): number {
	const value = Number(task.advanced_config.horizon_hours ?? 24);
	if (!Number.isFinite(value)) return 24;
	return Math.min(336, Math.max(1, Math.round(value)));
}

const DAY_MS = 86_400_000;
const isoDay = (date: Date) => date.toISOString().slice(0, 10);

/** Explicit test range, or the trailing validation window the backend would use. */
export function evaluationWindow(task: ForecastTask, profile: EdaProfile | null): { start: string; end: string } | null {
	const { test_start: start, test_end: end } = task.advanced_config;
	if (typeof start === "string" && typeof end === "string") return { start: start.slice(0, 10), end: end.slice(0, 10) };
	const lastTimestamp = profile?.time_coverage.end;
	if (!lastTimestamp) return null;
	const days = Number(task.advanced_config.validation_days ?? Math.ceil(horizonHours(task) / 24));
	const last = new Date(lastTimestamp);
	return { start: isoDay(new Date(last.getTime() - days * DAY_MS)), end: isoDay(last) };
}

/** Lookback window in days: the task's explicit `lookback_days` for a chosen model, else the catalog default. */
function lookbackFor(task: ForecastTask, model: CatalogModel, auto: boolean): number | null {
	const explicit = auto ? null : finiteNumber(task.advanced_config.lookback_days);
	return explicit ?? model.lookback?.default_days ?? null;
}

/** Models a run will consider: the chosen one, or the auto tournament's candidates. */
export function candidateModels(task: ForecastTask, catalog: ModelCatalog): CatalogModel[] {
	let ids: string[];
	if (task.model_id !== "auto") ids = [task.model_id];
	else if (Array.isArray(task.advanced_config.auto_candidates)) ids = task.advanced_config.auto_candidates as string[];
	else ids = catalog.auto.candidates;
	const byId = new Map(catalog.models.map(model => [model.id, model]));
	return ids.flatMap(id => (byId.has(id) ? [byId.get(id)!] : []));
}

function finiteNumber(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A valid IANA zone name (`Europe/Amsterdam`, `UTC`); not an offset such as `+01:00`, which the engine rejects. */
function isIanaZone(value: unknown): value is string {
	if (typeof value !== "string" || !/^[A-Za-z]/.test(value)) return false;
	try {
		new Intl.DateTimeFormat("en", { timeZone: value });
		return true;
	} catch {
		return false;
	}
}

/** An ISO timestamp that ends in a UTC offset (`Z`, `+01:00`, `+0100`) names an absolute instant; mirrors the engine's parser. */
const ISO_OFFSET = /\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|[+-]\d{2}(?::?\d{2})?)$/;

/**
 * Whether the dataset's timestamps lack a UTC offset. The profile's own `time_coverage.tz_aware` decides: its
 * start/end are normalised to UTC, so their text cannot tell naive from aware. Profiles written before that field
 * existed (`tz_aware` absent) fall back to the start string's suffix, which cannot see a naive CSV profiled as
 * `+00:00`; the engine still rejects it, only later. `firstSeen` is the offending start string, only from the fallback.
 */
function naiveTimestamps(profile: EdaProfile | null): { source: string; firstSeen: string | null } | null {
	const coverage = profile?.time_coverage;
	if (!coverage) return null;
	if (typeof coverage.tz_aware === "boolean") return coverage.tz_aware ? null : { source: "profile.time_coverage.tz_aware", firstSeen: null };
	const start = coverage.start;
	return typeof start === "string" && !ISO_OFFSET.test(start) ? { source: "profile.time_coverage.start", firstSeen: start } : null;
}

/** `advanced_config.issued_covariates[name]` as {column, lead_hours}; null when absent or malformed. */
function issuedSpec(task: ForecastTask, name: string): { column: string; leadHours: number } | null {
	const all = task.advanced_config.issued_covariates;
	const spec = isRecord(all) ? all[name] : undefined;
	if (!isRecord(spec)) return null;
	const leadHours = finiteNumber(spec.lead_hours);
	return typeof spec.column === "string" && leadHours !== null ? { column: spec.column, leadHours } : null;
}

/** The chosen model when it brings its own weather issued before its gate (`gate_safe_weather` in the catalog). */
interface SelfGated {
	name: string;
	weather: GateSafeWeather;
}

function milestoneIssues(
	task: ForecastTask,
	profile: EdaProfile | null,
	milestone: Milestone,
	selfGated: SelfGated | null,
	report: (severity: Severity, id: string, source: string, message: string) => void,
): void {
	if (selfGated) {
		// The model builds its own inputs at its own gate: the task's timezone, data_timezone and horizon_hours do not
		// move it, so those rules do not apply. Only the milestone it implements can be asked of it.
		const { weather } = selfGated;
		if (weather.milestone !== milestone.id) {
			report(
				"block",
				"milestone.model_gate_mismatch",
				"model-catalog.gate_safe_weather.milestone",
				`${selfGated.name} implements the ${weather.milestone} gate (${weather.gate}), not ${milestone.id} (${milestone.gate}); choose a model built for ${milestone.id}.`,
			);
		} else {
			report(
				"info",
				"milestone.model_gate",
				"model-catalog.gate_safe_weather",
				`${selfGated.name} issues at its own ${weather.milestone} gate (${weather.gate}) and brings its own gate-safe weather: ${weather.description} The task's timezone, data_timezone and horizon_hours do not move that gate.`,
			);
		}
	} else {
		gateIssues(task, profile, milestone, report);
	}
	covariateIssues(task, milestone, report);
}

function gateIssues(
	task: ForecastTask,
	profile: EdaProfile | null,
	milestone: Milestone,
	report: (severity: Severity, id: string, source: string, message: string) => void,
): void {
	// The gate is a local clock time. Without the site's zone the engine issues on the dataset's clock
	// (UTC data: 1-2 h after the real gate); naive timestamps also need the zone they were written in.
	if (!isIanaZone(task.advanced_config.timezone)) {
		report(
			"block",
			"milestone.timezone_missing",
			"task.advanced_config.timezone",
			`The ${milestone.id} gate (${milestone.gate}) is a local clock time, but the task has no valid IANA 'timezone' (e.g. Europe/Amsterdam): the engine would issue on the dataset's clock, 1-2 h off the real gate. Set advanced_config.timezone.`,
		);
	} else {
		const naive = naiveTimestamps(profile);
		if (naive !== null && !isIanaZone(task.advanced_config.data_timezone)) {
			report(
				"block",
				"milestone.data_timezone_missing",
				`task.advanced_config.data_timezone vs ${naive.source}`,
				`The dataset's timestamps have no UTC offset${naive.firstSeen === null ? "" : ` (first one: '${naive.firstSeen}')`}, so the engine cannot tell which clock they are written in; a wrong guess shifts the ${milestone.id} gate (${milestone.gate}) by 1-2 h. Set advanced_config.data_timezone to the zone they use (e.g. UTC).`,
			);
		}
	}
	const gateLead = milestone.gateLeadHours;
	const horizon = horizonHours(task);
	const issueLead = Math.max(0, horizon - ISSUE_REFERENCE_HOURS);
	if (issueLead < gateLead) {
		report(
			"block",
			"milestone.issue_after_gate",
			"task.advanced_config.horizon_hours",
			`A ${horizon} h horizon issues the forecast ${issueLead} h before D 00:00, after the ${milestone.id} gate (${milestone.gate}, ${gateLead} h before D 00:00). It would see target values the real run does not have; use a horizon of at least ${gateLead + ISSUE_REFERENCE_HOURS} h.`,
		);
	} else if (issueLead > gateLead) {
		report(
			"confirm",
			"milestone.issue_before_gate",
			"task.advanced_config.horizon_hours",
			`A ${horizon} h horizon issues the forecast ${issueLead} h before D 00:00, earlier than the ${milestone.id} gate (${milestone.gate}). It is leak-free but uses less recent target history than the real run.`,
		);
	}
}

/** Observed weather is never a gate-safe input, for any model: it needs a forecast that was issued before the gate. */
function covariateIssues(
	task: ForecastTask,
	milestone: Milestone,
	report: (severity: Severity, id: string, source: string, message: string) => void,
): void {
	const gateLead = milestone.gateLeadHours;
	// A forecast covers gateLead + 25 h from the gate; the last hour must already have been published at the gate.
	const requiredLead = gateLead + ISSUE_REFERENCE_HOURS;
	for (const name of task.selected_covariates) {
		if (CALENDAR_COVARIATES.has(name)) continue;
		const issued = issuedSpec(task, name);
		const source = `task.advanced_config.issued_covariates.${name}`;
		if (!issued) {
			report(
				"block",
				`milestone.${name}.not_issued`,
				source,
				`Covariate '${name}' is fed as observed values, so nothing shows it was published before the ${milestone.id} gate (${milestone.gate}). Map it to the forecast column that was issued before the gate via issued_covariates {column, lead_hours}.`,
			);
		} else if (issued.leadHours < requiredLead) {
			report(
				"block",
				`milestone.${name}.issued_late`,
				`${source}.lead_hours`,
				`Covariate '${name}' (forecast column '${issued.column}') was published ${issued.leadHours} h before its valid time; the ${milestone.id} gate (${milestone.gate}) needs at least ${requiredLead} h, so the last forecast hours were published after the gate.`,
			);
		}
	}
}

export function preflight({ task, profile, catalog, milestone, config }: PreflightInput): PreflightIssue[] {
	const issues: PreflightIssue[] = [];
	const report = (severity: Severity, id: string, source: string, message: string) =>
		void issues.push({ id, severity, message, source });

	if (task.dataset_id === null) report("block", "dataset_missing", "task.dataset_id", "No dataset selected.");
	if (!task.target_column) report("block", "target_missing", "task.target_column", "No target column selected.");
	if (!task.timestamp_column) report("block", "timestamp_missing", "task.timestamp_column", "No timestamp column selected.");
	if (!profile) report("block", "profile_missing", "task.eda_profile", "The dataset has not been profiled yet.");

	const auto = task.model_id === "auto";
	const chosen = auto ? undefined : catalog.models.find(model => model.id === task.model_id);
	const selfGated: SelfGated | null = chosen?.gate_safe_weather ? { name: chosen.name, weather: chosen.gate_safe_weather } : null;
	if (!auto && !catalog.models.some(model => model.id === task.model_id)) {
		report("block", "model_unknown", "model-catalog", `Model '${task.model_id}' is not in the catalog.`);
	}

	const stepMinutes = resolutionMinutes(profile?.resolution);
	const horizon = horizonHours(task);
	const selected = new Set(task.selected_covariates);
	const window = evaluationWindow(task, profile);
	const candidates = candidateModels(task, catalog);
	// In auto mode the backend silently skips these; if all are skipped nothing can run.
	let skipped = 0;

	for (const model of candidates) {
		if (!model.available) {
			skipped += 1;
			const why = model.unavailable_reason ?? "no reason given";
			report(
				auto ? "info" : "block",
				`${model.id}.unavailable`,
				"model-catalog.available",
				`${model.name} is unavailable (${why}).${auto ? " The auto tournament skips it." : ""}`,
			);
			continue;
		}
		if (stepMinutes !== null && model.resolution_minutes !== null && stepMinutes !== model.resolution_minutes) {
			report(
				"block",
				`${model.id}.resolution`,
				"model-catalog.resolution_minutes vs profile.resolution",
				`${model.name} expects ${model.resolution_minutes}-minute steps; the data is ${profile?.resolution}. Resample the dataset or choose another model.`,
			);
		}
		const absent = model.required_covariates.filter(name => !selected.has(name));
		if (absent.length > 0) {
			skipped += 1;
			report(
				auto ? "info" : "block",
				`${model.id}.covariates`,
				"model-catalog.required_covariates",
				`${model.name} was trained with covariates that are not selected: ${absent.join(", ")}.${auto ? " The auto tournament drops it." : ""}`,
			);
		}
		if (model.output_chunk_length !== null && model.resolution_minutes !== null) {
			const native = (model.output_chunk_length * model.resolution_minutes) / 60;
			if (horizon > native) {
				report(
					"confirm",
					`${model.id}.rollout`,
					"model-catalog.output_chunk_length",
					`The ${horizon} h horizon is longer than ${model.name}'s native ${native} h, so it feeds back its own forecasts; error grows with lead time.`,
				);
			}
		}
		const trained = model.training_period;
		if (trained && window && window.start <= trained.end && window.end >= trained.start) {
			report(
				"confirm",
				`${model.id}.in_sample`,
				"model-catalog.training_period",
				`Evaluation ${window.start}..${window.end} overlaps ${model.name}'s training data ${trained.start}..${trained.end}; its scores would be in-sample.`,
			);
		}
		const lookbackDays = lookbackFor(task, model, auto);
		const historyDays = profile ? profile.time_coverage.span_hours / 24 : null;
		if (lookbackDays !== null && historyDays !== null && historyDays < lookbackDays) {
			skipped += 1;
			report(
				auto ? "info" : "block",
				`${model.id}.history`,
				"profile.time_coverage.span_hours vs model-catalog.lookback",
				`${model.name} needs ${lookbackDays} d of history; the dataset spans ${Math.round(historyDays * 100) / 100} d.${auto ? " The auto tournament drops it." : ""}`,
			);
		}
	}

	if (auto && candidates.length > 0 && skipped >= candidates.length) {
		report("block", "auto_empty", "model-catalog", "No auto candidate is usable (all unavailable or missing covariates).");
	}
	if (profile && profile.missing_percentage > 20) {
		report("confirm", "missing_data", "profile.missing_percentage", `${profile.missing_percentage}% of target values are missing.`);
	}

	// The backend falls back to a default site (Eindhoven); a run must name its own.
	const latitude = finiteNumber(task.advanced_config.latitude);
	const longitude = finiteNumber(task.advanced_config.longitude);
	const onEarth = latitude !== null && longitude !== null && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180;
	// A model that brings its own weather fetches nothing for the site, so a missing site changes nothing for it.
	if (!onEarth && !selfGated) {
		report(
			"block",
			"site_missing",
			"task.advanced_config.latitude/longitude",
			"No valid site coordinates (latitude -90..90, longitude -180..180); the backend would silently use its default site.",
		);
	}

	// Inputs: selected covariates and the forecast columns behind issued_covariates.
	const forbidden = (config?.forbiddenInputs ?? DEFAULT_FORBIDDEN_INPUTS).map(entry => entry.toLowerCase());
	const inputs = task.selected_covariates.map(name => ({ name, source: "task.selected_covariates" }));
	for (const name of task.selected_covariates) {
		const issued = issuedSpec(task, name);
		if (issued) inputs.push({ name: issued.column, source: `task.advanced_config.issued_covariates.${name}.column` });
	}
	for (const input of inputs) {
		const marker = forbidden.find(entry => input.name.toLowerCase().includes(entry));
		if (marker) {
			report(
				"block",
				`forbidden_input.${input.name}`,
				input.source,
				`'${input.name}' contains '${marker}': the nomination and values derived from it are a scoring reference only and cannot be a model input.`,
			);
		}
	}

	const requestedMilestone = milestone ?? (typeof task.advanced_config.milestone === "string" ? task.advanced_config.milestone : undefined);
	if (requestedMilestone !== undefined) {
		const table: Readonly<Record<string, Milestone>> = config?.milestones ?? MILESTONES;
		const known = table[requestedMilestone];
		if (known) milestoneIssues(task, profile, known, selfGated, report);
		else {
			report("block", "milestone_unknown", "task.advanced_config.milestone", `Unknown milestone '${requestedMilestone}'; expected one of ${Object.keys(table).join(", ")}.`);
		}
	}

	// Baseline: the dataset's nomination column, scored on the same rows (§4.3).
	const target = task.target_column?.toLowerCase() ?? null;
	if (target !== null && target.includes(BASELINE_MARKER)) {
		report(
			"confirm",
			"no_baseline",
			"task.target_column",
			`The target '${task.target_column}' is the nomination itself, so there is no baseline to compare with; the run cannot show it beats the nomination.`,
		);
	} else if (target !== null && profile?.numeric_columns && !profile.numeric_columns.some(column => column.toLowerCase().includes(BASELINE_MARKER))) {
		report("info", "no_baseline", "profile.numeric_columns", "The dataset has no nomination column, so the run is not compared with a baseline.");
	}
	return issues;
}

/** Issues still open: every block, plus confirms the user has not acknowledged. */
export function unresolved(issues: readonly PreflightIssue[], acknowledged: readonly string[]): PreflightIssue[] {
	return issues.filter(issue => issue.severity === "block" || (issue.severity === "confirm" && !acknowledged.includes(issue.id)));
}

/**
 * Pure preflight check verifying a tool list against a pinned `ToolManifest`.
 * Returns blocking issues for any added, removed, or schema-changed tool.
 */
export function preflightToolManifest(tools: readonly EzcTool[], expected: ToolManifest): PreflightIssue[] {
	const actual = computeToolManifest(tools);
	const diff = diffToolManifests(actual, expected);
	const issues: PreflightIssue[] = [];
	for (const name of diff.added) {
		issues.push({
			id: `tool_manifest.added.${name}`,
			severity: "block",
			source: "tool_manifest",
			message: `Unexpected tool '${name}' is not in the pinned tool manifest.`,
		});
	}
	for (const name of diff.removed) {
		issues.push({
			id: `tool_manifest.removed.${name}`,
			severity: "block",
			source: "tool_manifest",
			message: `Curated tool '${name}' is missing from the registered tool list.`,
		});
	}
	for (const item of diff.changed) {
		const sides = [item.inputSchemaChanged ? "input" : "", item.outputSchemaChanged ? "output" : ""].filter(Boolean);
		issues.push({
			id: `tool_manifest.changed.${item.name}`,
			severity: "block",
			source: "tool_manifest",
			message: `Tool '${item.name}' ${sides.join("+") || "schema"} changed unexpectedly.`,
		});
	}
	if (issues.length === 0 && actual.fingerprint !== expected.fingerprint) {
		issues.push({
			id: "tool_manifest.fingerprint_mismatch",
			severity: "block",
			source: "tool_manifest",
			message: `Tool manifest fingerprint mismatch (${actual.fingerprint} !== ${expected.fingerprint}).`,
		});
	}
	return issues;
}
