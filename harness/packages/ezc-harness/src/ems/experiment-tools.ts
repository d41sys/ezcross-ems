/**
 * Read-only experiment tools. `GET /experiments/{id}` returns every time step of a run (65 kB for one
 * day at 15 minutes), so `get_experiment` hands the model the KPIs and a summary in fixed units: power
 * averaged per hour, energy per building, the peak and the solver's evidence.
 */

import { type Static, Type } from "@sinclair/typebox";
import { defineTool, type EzcTool } from "../tool.ts";
import type { BackendClient, ExperimentRecord } from "./backend.ts";
import { backendFailure } from "./forecast-tools.ts";

export interface ExperimentToolDeps {
	backend: BackendClient;
}

/** A longer run gets wider periods, so its table never has more rows than this. */
const MAX_PERIODS = 48;
const MAX_BUILDINGS = 20;
const MAX_EVIDENCE = 30;
/** Most the backend lists in one call. */
const LIST_PAGE = 200;

const NullableNumber = Type.Union([Type.Number(), Type.Null()]);
const NullableString = Type.Union([Type.String(), Type.Null()]);
const KpisSchema = Type.Record(Type.String(), Type.Number());

const ExperimentHeadSchema = Type.Object({
	experiment_id: Type.Integer(),
	name: Type.String(),
	service: Type.String(),
	engine: Type.String(),
	status: Type.String(),
	created_at: Type.String(),
	kpis: KpisSchema,
});

const PeriodSchema = Type.Object({
	from: Type.String(),
	grid_import_kw: Type.Number(),
	grid_export_kw: Type.Number(),
	demand_kw: Type.Optional(Type.Number()),
	pv_kw: Type.Optional(Type.Number()),
	battery_charge_kw: Type.Optional(Type.Number()),
	battery_discharge_kw: Type.Optional(Type.Number()),
	import_price_eur_per_kwh: Type.Optional(Type.Number()),
});

const BuildingSchema = Type.Object({
	name: Type.String(),
	demand_kwh: Type.Number(),
	pv_kwh: Type.Number(),
	grid_import_kwh: Type.Number(),
	grid_export_kwh: Type.Number(),
	battery_charge_kwh: Type.Number(),
	battery_discharge_kwh: Type.Number(),
	peak_import_kw: Type.Number(),
	peak_import_at: Type.String(),
	battery_level: Type.Union([
		Type.Object({ min: Type.Number(), max: Type.Number(), end: Type.Number(), unit: Type.Union([Type.Literal("%"), Type.Literal("kWh")]) }),
		Type.Null(),
	]),
});

const DispatchSchema = Type.Object({
	step_minutes: Type.Number(),
	steps: Type.Integer(),
	grid_import_kwh: Type.Number(),
	grid_export_kwh: Type.Number(),
	peak_import_kw: Type.Number(),
	peak_import_at: Type.String(),
	period_minutes: Type.Number(),
	periods: Type.Array(PeriodSchema),
	buildings: Type.Array(BuildingSchema),
	buildings_total: Type.Integer(),
	not_summarised: Type.Array(Type.String()),
});

const GetExperimentOutputSchema = Type.Composite([
	ExperimentHeadSchema,
	Type.Object({
		completed_at: NullableString,
		error: NullableString,
		algorithms: Type.Array(Type.Object({ id: Type.String(), status: NullableString, solver: NullableString, kpis: KpisSchema })),
		dispatch: Type.Union([DispatchSchema, Type.Null()]),
		solver_evidence: Type.Union([
			Type.Object({
				objective_terms: KpisSchema,
				constraints: Type.Array(Type.Object({ name: Type.String(), status: Type.String(), slack: NullableNumber })),
			}),
			Type.Null(),
		]),
	}),
]);

const ListExperimentsOutputSchema = Type.Object({
	total: Type.Integer(),
	/** The backend held more runs than one call lists, so `total` is a lower bound. */
	more_exist: Type.Boolean(),
	experiments: Type.Array(ExperimentHeadSchema),
});

type Dispatch = Static<typeof DispatchSchema>;
type Row = Record<string, unknown>;

function isRow(value: unknown): value is Row {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function rowsOf(value: unknown): Row[] {
	return Array.isArray(value) ? value.filter(isRow) : [];
}

function finite(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function text(value: unknown): string | null {
	return typeof value === "string" && value !== "" ? value : null;
}

function round(value: number): number {
	return Math.round(value * 1000) / 1000;
}

/** Only the finite numbers of a KPI record. */
function numbersOf(value: unknown): Record<string, number> {
	if (!isRow(value)) return {};
	return Object.fromEntries(Object.entries(value).flatMap(([key, item]) => (finite(item) === null ? [] : [[key, item as number]])));
}

/** KPIs of a run. MetaLearn has no bill baseline and stores its aggregator margin as `cost_saving` too; that copy is no saving. */
function kpisOf(value: unknown): Record<string, number> {
	const kpis = numbersOf(value);
	if (kpis.cost_saving !== undefined && kpis.cost_saving === kpis.aggregator_margin_eur) delete kpis.cost_saving;
	return kpis;
}

/** Values of the first of `keys` the rows carry; a missing step counts as 0. Null when they carry none. */
function series(rows: readonly Row[], ...keys: string[]): number[] | null {
	const key = keys.find(name => rows.some(row => finite(row[name]) !== null));
	return key === undefined ? null : rows.map(row => finite(row[key]) ?? 0);
}

function zeros(length: number): number[] {
	return new Array<number>(length).fill(0);
}

function sum(values: readonly number[]): number {
	return values.reduce((total, value) => total + value, 0);
}

function peakIndex(values: readonly number[]): number {
	return values.reduce((best, value, index) => (value > values[best]! ? index : best), 0);
}

/** Minutes after midnight of `HH:MM`. */
function clockMinutes(row: Row | undefined): number | null {
	const match = /^(\d{1,2}):(\d{2})$/.exec(text(row?.t) ?? "");
	return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

function stepMinutes(rows: readonly Row[], experiment: ExperimentRecord): number | null {
	const seconds = finite(experiment.metalearn_config?.seconds_per_time_step);
	if (seconds !== null && seconds > 0) return seconds / 60;
	const first = clockMinutes(rows[0]);
	const second = clockMinutes(rows[1]);
	if (first === null || second === null) return null;
	const step = (second - first + 1440) % 1440;
	return step > 0 ? step : null;
}

/**
 * Demand and PV of a building in kW. MetaLearn runs store these two as kWh per step next to powers in
 * kW, without saying so. The energy balance of the rows does: demand - pv + charge - discharge is the
 * net load. Only rows that balance as energy, and not as power, are converted.
 */
function loadInKw(rows: readonly Row[], hours: number): { demand: number[]; pv: number[] } {
	const demand = series(rows, "demand") ?? zeros(rows.length);
	const pv = series(rows, "pv") ?? zeros(rows.length);
	const net = series(rows, "netLoad");
	if (net === null) return { demand, pv };
	const charge = series(rows, "batteryCharge") ?? zeros(rows.length);
	const discharge = series(rows, "batteryDischarge") ?? zeros(rows.length);
	const tolerance = 0.01 + 0.005 * Math.max(...net.map(Math.abs));
	const balances = (scale: number) =>
		net.every((value, i) => Math.abs((demand[i]! - pv[i]!) * scale + charge[i]! - discharge[i]! - value) <= tolerance);
	if (balances(1) || !balances(1 / hours)) return { demand, pv };
	return { demand: demand.map(value => value / hours), pv: pv.map(value => value / hours) };
}

/** `soe` is energy in kWh; without it `soc` of a building row is a percentage. */
function batteryLevel(rows: readonly Row[]): Static<typeof BuildingSchema>["battery_level"] {
	const key = rows.some(row => finite(row.soe) !== null) ? "soe" : "soc";
	const levels = rows.flatMap(row => finite(row[key]) ?? []);
	if (levels.length === 0 || levels.every(level => level === 0)) return null;
	return {
		min: round(Math.min(...levels)),
		max: round(Math.max(...levels)),
		end: round(levels.at(-1)!),
		unit: key === "soe" ? "kWh" : "%",
	};
}

/** Site columns the summary covers; `netLoad` is import minus export. Any other column is named in `not_summarised`. */
const SUMMARISED: Readonly<Record<string, true>> = {
	t: true,
	hour: true,
	timeStep: true,
	demand: true,
	pv: true,
	gridImport: true,
	gridExport: true,
	batteryCharge: true,
	batteryDischarge: true,
	netLoad: true,
	substationImport: true,
	substationExport: true,
	retailTariffImp: true,
};

/** Null when the run stored no dispatch (a forecast) or its steps carry no readable clock time. */
function summariseDispatch(experiment: ExperimentRecord): Dispatch | null {
	const results = experiment.results ?? {};
	const aggregator = rowsOf(results.aggregatorChartData);
	const site = aggregator.length > 0 ? aggregator : rowsOf(results.chartData);
	const gridImport = aggregator.length > 0 ? series(site, "substationImport") : series(site, "gridImport", "substationImport");
	const step = stepMinutes(site, experiment);
	if (gridImport === null || step === null) return null;
	const hours = step / 60;
	const gridExport = series(site, aggregator.length > 0 ? "substationExport" : "gridExport") ?? zeros(site.length);

	const start = clockMinutes(site[0]) ?? 0;
	const multiDay = start + site.length * step > 1440;
	const at = (index: number): string => {
		const minutes = start + index * step;
		const clock = `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(Math.floor(minutes % 60)).padStart(2, "0")}`;
		return multiDay ? `day ${Math.floor(minutes / 1440) + 1} ${clock}` : clock;
	};

	const buildingRows = Object.entries(isRow(results.buildingChartData) ? results.buildingChartData : {})
		.map(([name, rows]) => ({ name, rows: rowsOf(rows) }))
		.filter(building => building.rows.length > 0);
	const loads = buildingRows.map(({ name, rows }) => ({
		name,
		rows,
		...loadInKw(rows, hours),
		charge: series(rows, "batteryCharge") ?? zeros(rows.length),
		discharge: series(rows, "batteryDischarge") ?? zeros(rows.length),
	}));

	/** One value per site step: the buildings together, or the site's own column when there are none. */
	const siteSeries = (part: "demand" | "pv" | "charge" | "discharge", column: string): number[] | null => {
		if (loads.length === 0) return series(site, column);
		if (loads.some(load => load.rows.length !== site.length)) return null;
		return site.map((_, i) => loads.reduce((total, load) => total + load[part][i]!, 0));
	};
	const demand = siteSeries("demand", "demand");
	const pv = siteSeries("pv", "pv");
	const charge = siteSeries("charge", "batteryCharge");
	const discharge = siteSeries("discharge", "batteryDischarge");
	const tariff = series(site, "retailTariffImp");
	const price = tariff?.some(value => value !== 0) ? tariff : null; // the engine writes 0 for a tariff it does not have

	const perPeriod = Math.max(1, Math.round((Math.ceil((site.length * hours) / MAX_PERIODS) * 60) / step));
	const mean = (values: readonly number[], from: number): number => {
		const slice = values.slice(from, from + perPeriod);
		return round(sum(slice) / slice.length);
	};
	const periods: Dispatch["periods"] = [];
	for (let from = 0; from < site.length; from += perPeriod) {
		periods.push({
			from: at(from),
			grid_import_kw: mean(gridImport, from),
			grid_export_kw: mean(gridExport, from),
			...(demand ? { demand_kw: mean(demand, from) } : {}),
			...(pv ? { pv_kw: mean(pv, from) } : {}),
			...(charge ? { battery_charge_kw: mean(charge, from) } : {}),
			...(discharge ? { battery_discharge_kw: mean(discharge, from) } : {}),
			...(price ? { import_price_eur_per_kwh: mean(price, from) } : {}),
		});
	}

	const peak = peakIndex(gridImport);
	return {
		step_minutes: step,
		steps: site.length,
		grid_import_kwh: round(sum(gridImport) * hours),
		grid_export_kwh: round(sum(gridExport) * hours),
		peak_import_kw: round(gridImport[peak]!),
		peak_import_at: at(peak),
		period_minutes: perPeriod * step,
		periods,
		buildings: loads.slice(0, MAX_BUILDINGS).map(load => {
			const taken = series(load.rows, "gridImport") ?? zeros(load.rows.length);
			const fed = series(load.rows, "gridExport") ?? zeros(load.rows.length);
			const buildingPeak = peakIndex(taken);
			return {
				name: load.name,
				demand_kwh: round(sum(load.demand) * hours),
				pv_kwh: round(sum(load.pv) * hours),
				grid_import_kwh: round(sum(taken) * hours),
				grid_export_kwh: round(sum(fed) * hours),
				battery_charge_kwh: round(sum(load.charge) * hours),
				battery_discharge_kwh: round(sum(load.discharge) * hours),
				peak_import_kw: round(taken[buildingPeak]!),
				peak_import_at: at(buildingPeak),
				battery_level: batteryLevel(load.rows),
			};
		}),
		buildings_total: loads.length,
		not_summarised: Object.keys(site[0]!).filter(key => !Object.hasOwn(SUMMARISED, key)),
	};
}

function solverEvidence(results: Row | null) {
	const evidence = results?.solverEvidence;
	if (!isRow(evidence)) return null;
	const terms = isRow(evidence.objective_decomposition) ? numbersOf(evidence.objective_decomposition.components) : {};
	return {
		objective_terms: Object.fromEntries(Object.entries(terms).slice(0, MAX_EVIDENCE)),
		constraints: rowsOf(evidence.constraints)
			.slice(0, MAX_EVIDENCE)
			.map(row => ({ name: text(row.name) ?? "unnamed", status: text(row.status) ?? "unknown", slack: finite(row.slack) })),
	};
}

const UNIT_BY_SUFFIX: ReadonlyArray<readonly [suffix: string, unit: string]> = [
	["_eur_per_kwh", "EUR/kWh"],
	["_eur", "EUR"],
	["_kwh", "kWh"],
	["_kw", "kW"],
	["_pct", "%"],
	["_kg", "kg"],
	["_minutes", "min"],
];

/** The unit of each KPI and field that names one; a KPI without a known unit is left out. */
function unitsOf(names: Iterable<string>): Record<string, string> {
	const units: Record<string, string> = {};
	for (const name of names) {
		const unit = name === "cost_saving" ? "EUR" : UNIT_BY_SUFFIX.find(([suffix]) => name.endsWith(suffix))?.[1];
		if (unit) units[name] = unit;
	}
	return units;
}

const DISPATCH_FIELDS = [DispatchSchema, PeriodSchema, BuildingSchema].flatMap(schema => Object.keys(schema.properties));

function describeHead(experiment: ExperimentRecord): Static<typeof ExperimentHeadSchema> {
	return {
		experiment_id: experiment.id,
		name: experiment.name,
		service: experiment.service,
		engine: experiment.engine_id,
		status: experiment.status,
		created_at: experiment.created_at,
		kpis: kpisOf(experiment.results?.metrics),
	};
}

/** The stored KPI and the stored steps should name the same grid import; 2 % covers rounding. */
function importMismatch(kpis: Record<string, number>, dispatch: Dispatch): string {
	const stated = kpis.grid_import_kwh;
	if (stated === undefined || Math.abs(stated - dispatch.grid_import_kwh) <= 0.02 * Math.max(Math.abs(stated), dispatch.grid_import_kwh)) return "";
	return ` The KPIs do not describe this dispatch: they state ${stated} kWh of grid import, its steps add up to ${dispatch.grid_import_kwh} kWh. Tell the user, and do not rank this run against others by its KPIs.`;
}

function readHint(experiment: ExperimentRecord, kpis: Record<string, number>, dispatch: Dispatch | null): string {
	if (experiment.results === null) {
		return experiment.status === "failed"
			? "The run failed and stored no results. Tell the user what `error` says."
			: `The run is ${experiment.status} and has no results yet. Say so; do not guess them.`;
	}
	if (dispatch === null) {
		return experiment.service === "forecasting"
			? "A forecast run: `kpis` holds its errors and there is no dispatch."
			: "The run stored no dispatch that can be read. Report the KPIs and say the schedule is missing.";
	}
	const missing = dispatch.not_summarised.length > 0 ? ` Stored but not summarised here: ${dispatch.not_summarised.join(", ")}.` : "";
	return `Powers in \`periods\` are averages over ${dispatch.period_minutes} minutes; \`peak_import_kw\` is the highest single step. Report only these numbers.${missing}${importMismatch(kpis, dispatch)}`;
}

export function experimentTools(deps: ExperimentToolDeps): EzcTool[] {
	const getExperiment = defineTool({
		name: "get_experiment",
		description:
			"Read one experiment by its number: the 40 in EXP-40. Returns its status, KPIs and solver result, and for an optimisation the dispatch (grid import and export, demand, PV and battery power per hour, energy per building, the peak) with the solver's binding constraints. Use it to explain a dispatch, find what drove a result or compare experiments. Read-only.",
		parameters: Type.Object({
			experiment_id: Type.Integer({ minimum: 1, description: "Number of the experiment: 40 for EXP-40" }),
		}),
		outputSchema: GetExperimentOutputSchema,
		level: "read",
		replay: "safe",
		run: async (params, signal) => {
			try {
				const experiment = await deps.backend.getExperiment(params.experiment_id, signal);
				const algorithms = isRow(experiment.results?.perAlgorithm) ? Object.entries(experiment.results.perAlgorithm) : [];
				const dispatch = summariseDispatch(experiment);
				const head = describeHead(experiment);
				return {
					outcome: "ok",
					data: {
						...head,
						completed_at: experiment.completed_at,
						error: experiment.error_message,
						algorithms: algorithms.map(([id, value]) => {
							const algorithm = isRow(value) ? value : {};
							return { id, status: text(algorithm.status), solver: text(algorithm.solver), kpis: kpisOf(algorithm.kpis) };
						}),
						dispatch,
						solver_evidence: solverEvidence(experiment.results),
					},
					units: unitsOf([...Object.keys(head.kpis), ...(dispatch ? DISPATCH_FIELDS : [])]),
					hint: readHint(experiment, head.kpis, dispatch),
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	const listExperiments = defineTool({
		name: "list_experiments",
		description:
			"List the user's experiments, newest first, with number, name, service, status and KPIs. Use it to find an experiment or to pick others to compare with; read one with get_experiment. Read-only.",
		parameters: Type.Object({
			service: Type.Optional(
				Type.Union([Type.Literal("optimisation"), Type.Literal("forecasting")], { description: "Only runs of this service (default: both)" }),
			),
			limit: Type.Optional(Type.Integer({ minimum: 1, maximum: 100, description: "Most experiments to return (default 20)" })),
		}),
		outputSchema: ListExperimentsOutputSchema,
		level: "read",
		replay: "safe",
		run: async (params, signal) => {
			try {
				const listed = await deps.backend.listExperiments(LIST_PAGE, signal);
				const matching = params.service ? listed.filter(experiment => experiment.service === params.service) : listed;
				const experiments = matching.slice(0, params.limit ?? 20).map(describeHead);
				return {
					outcome: "ok",
					data: { total: matching.length, more_exist: listed.length === LIST_PAGE, experiments },
					units: unitsOf(experiments.flatMap(experiment => Object.keys(experiment.kpis))),
					hint: `${experiments.length} of ${matching.length} shown. Take the count from \`total\`; do not count the rows. Before you compare runs, read each one with get_experiment: it says when the KPIs of a run cannot be trusted. An aggregator margin is not a cost saving; do not compare the two.`,
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	return [getExperiment, listExperiments];
}
