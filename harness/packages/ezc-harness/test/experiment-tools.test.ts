import { describe, expect, it } from "bun:test";
import { createBackendClient, type ExperimentRecord, experimentTools, fakeBackend, type ToolEnvelope } from "../src/index.ts";

type Row = Record<string, number | string | null>;

function experiment(overrides: Partial<ExperimentRecord> = {}): ExperimentRecord {
	return {
		id: 40,
		name: "Day-ahead aggregator",
		service: "optimisation",
		engine_id: "metalearn",
		status: "completed",
		error_message: null,
		results: null,
		metalearn_config: null,
		created_at: "2026-09-14T10:47:51Z",
		completed_at: "2026-09-14T10:48:00Z",
		...overrides,
	};
}

function clock(minutes: number): string {
	return `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}

/** `steps` rows of `stepMinutes`; `row` gets the step index. */
function rows(steps: number, stepMinutes: number, row: (step: number) => Row): Row[] {
	return Array.from({ length: steps }, (_, step) => ({ t: clock(step * stepMinutes), timeStep: step, ...row(step) }));
}

async function read(name: "get_experiment" | "list_experiments", experiments: ExperimentRecord[], args: Record<string, unknown>) {
	const backend = fakeBackend();
	backend.experiments = experiments;
	const tools = experimentTools({ backend: createBackendClient({ baseUrl: backend.baseUrl, token: "t", fetch: backend.fetch }) });
	const tool = tools.find(candidate => candidate.name === name)!;
	return (await tool.execute("call", args as never)).details as ToolEnvelope<any>;
}

/** One building taking 8 kW, 2 kW from PV, 1 kW into the battery: 7 kW from the grid in every step. */
function buildingRow(load: (kw: number) => number): Row {
	return { demand: load(8), pv: load(2), batteryCharge: 1, batteryDischarge: 0, gridImport: 7, gridExport: 0, netLoad: 7, soc: 50 };
}

describe("get_experiment", () => {
	it("sums a quarter-hourly dispatch to energy and averages it per hour", async () => {
		const envelope = await read(
			"get_experiment",
			[
				experiment({
					results: {
						metrics: { grid_import_kwh: 168, note: "text", broken: null },
						aggregatorChartData: rows(96, 15, step => ({ substationImport: step === 53 ? 20 : 7, substationExport: 0, retailTariffImp: 0.14 })),
						buildingChartData: { Office: rows(96, 15, () => buildingRow(kw => kw)) },
					},
				}),
			],
			{ experiment_id: 40 },
		);
		expect(envelope.outcome).toBe("ok");
		expect(envelope.data.kpis).toEqual({ grid_import_kwh: 168 });
		expect(envelope.units).toMatchObject({ grid_import_kwh: "kWh", peak_import_kw: "kW", import_price_eur_per_kwh: "EUR/kWh", step_minutes: "min" });
		const { dispatch } = envelope.data;
		expect(dispatch).toMatchObject({ step_minutes: 15, steps: 96, period_minutes: 60, peak_import_kw: 20, peak_import_at: "13:15", grid_import_kwh: 171.25 });
		expect(dispatch.periods).toHaveLength(24);
		expect(dispatch.periods[13]).toEqual({
			from: "13:00",
			grid_import_kw: 10.25,
			grid_export_kw: 0,
			demand_kw: 8,
			pv_kw: 2,
			battery_charge_kw: 1,
			battery_discharge_kw: 0,
			import_price_eur_per_kwh: 0.14,
		});
		expect(dispatch.buildings[0]).toMatchObject({ name: "Office", demand_kwh: 192, pv_kwh: 48, grid_import_kwh: 168, battery_level: { min: 50, max: 50, end: 50, unit: "%" } });
	});

	it("reads demand and PV stored as kWh per step as the same power", async () => {
		const stored = (load: (kw: number) => number) =>
			experiment({
				results: {
					aggregatorChartData: rows(96, 15, () => ({ substationImport: 7, substationExport: 0 })),
					buildingChartData: { Office: rows(96, 15, () => buildingRow(load)) },
				},
			});
		const power = await read("get_experiment", [stored(kw => kw)], { experiment_id: 40 });
		const energy = await read("get_experiment", [stored(kw => kw / 4)], { experiment_id: 40 });
		expect(energy.data.dispatch).toEqual(power.data.dispatch);
		expect(energy.data.dispatch.buildings[0].demand_kwh).toBe(192);
	});

	it("does not pass an aggregator margin off as a cost saving", async () => {
		const run = (cost_saving: number) => experiment({ results: { metrics: { aggregator_margin_eur: 13.7, cost_saving } } });
		const kpis = async (saving: number) => (await read("get_experiment", [run(saving)], { experiment_id: 40 })).data.kpis;
		expect(await kpis(13.7)).toEqual({ aggregator_margin_eur: 13.7 });
		expect(await kpis(20)).toEqual({ aggregator_margin_eur: 13.7, cost_saving: 20 });
		expect((await read("list_experiments", [run(13.7)], {})).data.experiments[0].kpis).toEqual({ aggregator_margin_eur: 13.7 });
	});

	it("warns when the KPIs do not belong to the stored dispatch", async () => {
		const hint = async (grid_import_kwh: number) => {
			const run = experiment({ results: { metrics: { grid_import_kwh }, chartData: rows(24, 60, () => ({ demand: 5, pv: 0, gridImport: 5 })) } });
			return (await read("get_experiment", [run], { experiment_id: 40 })).hint;
		};
		expect(await hint(4567.8)).toContain("do not describe this dispatch");
		expect(await hint(120.4)).not.toContain("do not describe this dispatch");
	});

	it("widens the periods of a long run and names the day", async () => {
		const { data } = await read(
			"get_experiment",
			[experiment({ results: { chartData: rows(168, 60, step => ({ demand: 5, pv: 0, gridImport: step === 30 ? 9 : 5, gridExport: 0 })) } })],
			{ experiment_id: 40 },
		);
		expect(data.dispatch.period_minutes).toBe(240);
		expect(data.dispatch.periods).toHaveLength(42);
		expect(data.dispatch.periods[7].from).toBe("day 2 04:00");
		expect(data.dispatch.peak_import_at).toBe("day 2 06:00");
	});

	it("names a stored column it does not summarise instead of guessing its meaning", async () => {
		const envelope = await read(
			"get_experiment",
			[experiment({ results: { chartData: rows(24, 60, () => ({ demand: 5, pv: 0, gridImport: 5, battery: 2.5 })) } })],
			{ experiment_id: 40 },
		);
		expect(envelope.data.dispatch.not_summarised).toEqual(["battery"]);
		expect(envelope.hint).toContain("battery");
	});

	it("says there is no dispatch for a forecast and no results for a run that has not finished", async () => {
		const forecast = await read(
			"get_experiment",
			[experiment({ service: "forecasting", results: { metrics: { mae: 12.5 }, chartData: [{ t: "D1 00:00", actual: 1, forecasted: 2 }] } })],
			{ experiment_id: 40 },
		);
		expect(forecast).toMatchObject({ outcome: "ok", data: { kpis: { mae: 12.5 }, dispatch: null } });
		const running = await read("get_experiment", [experiment({ status: "running", completed_at: null })], { experiment_id: 40 });
		expect(running).toMatchObject({ outcome: "ok", data: { status: "running", kpis: {}, dispatch: null, solver_evidence: null } });
		expect(running.hint).toContain("no results yet");
	});

	it("is not found for an experiment the user cannot see", async () => {
		expect(await read("get_experiment", [experiment()], { experiment_id: 41 })).toMatchObject({ outcome: "not_found", data: { status: 404 } });
	});
});

describe("list_experiments", () => {
	it("gives the total of the matching runs, not of the rows it returns", async () => {
		const runs = Array.from({ length: 5 }, (_, i) => experiment({ id: 50 - i, service: i % 2 ? "forecasting" : "optimisation" }));
		const { data } = await read("list_experiments", runs, { service: "optimisation", limit: 2 });
		expect(data).toMatchObject({ total: 3, more_exist: false });
		expect(data.experiments.map((run: { experiment_id: number }) => run.experiment_id)).toEqual([50, 48]);
	});
});
