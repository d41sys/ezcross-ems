import { describe, expect, it } from "bun:test";
import { collectValues, extractNumbers, isSupported, isTrivial } from "../src/extensions/builtin/claim-numbers.ts";

/** Which of the numbers written in `answer` have no support in `tool`? */
function unsupported(answer: string, tool: unknown, ignoreSmallIntegers = 10): string[] {
	const known = collectValues(tool);
	return extractNumbers(answer)
		.filter(token => !isTrivial(token, ignoreSmallIntegers))
		.filter(token => !isSupported(token, known))
		.map(token => token.text);
}

describe("claim number matching", () => {
	it("reads thousand separators in US, EU and Swiss style", () => {
		const tool = { mae: 4179.65, big: 1234567.5 };
		expect(unsupported("MAE 4,180", tool)).toEqual([]);
		expect(unsupported("MAE 4.180", tool)).toEqual([]);
		expect(unsupported("MAE 4\u202f180 and 4\u00a0180", tool)).toEqual([]);
		expect(unsupported("MAE 4'180", tool)).toEqual([]);
		expect(unsupported("total 1,234,567.5 and 1.234.567,5", tool)).toEqual([]);
	});

	it("keeps ASCII-space groups and list commas as separate numbers", () => {
		expect(unsupported("rows 7 150", { rows: 7150 })).toEqual(["150"]);
		expect(unsupported("lags 12,34,56", { lags: [12, 34, 56] })).toEqual(["12,34"]);
	});

	it("accepts a value rounded to the displayed precision, and nothing coarser or finer", () => {
		const tool = { mae: 4179.654 };
		expect(unsupported("4,180 kWh", tool)).toEqual([]);
		expect(unsupported("4,179.7 kWh", tool)).toEqual([]);
		expect(unsupported("4,179.65 kWh", tool)).toEqual([]);
		expect(unsupported("4,179.66 kWh", tool)).toEqual(["4,179.66"]);
		expect(unsupported("about 4,200 kWh", tool)).toEqual(["4,200"]);
	});

	it("treats trailing zeros as written precision", () => {
		expect(unsupported("12.50 and 12.0", { a: 12.5, b: 12 })).toEqual([]);
		expect(unsupported("12.50", { a: 12.54 })).toEqual(["12.50"]);
	});

	it("matches percentages against percent values and against fractions", () => {
		expect(unsupported("12.3%", { share: 0.1234 })).toEqual([]);
		expect(unsupported("42%", { progress_pct: 42 })).toEqual([]);
		expect(unsupported("13%", { share: 0.1234 })).toEqual(["13%"]);
		expect(unsupported("0.12", { progress_pct: 12 })).toEqual(["0.12"]);
	});

	it("ignores the sign of a number", () => {
		expect(unsupported("the model is 340 lower", { mae_delta: -339.7 })).toEqual([]);
		expect(unsupported("-339.7", { mae_delta: 339.7 })).toEqual([]);
	});

	it("tries both readings of an ambiguous lone separator", () => {
		expect(unsupported("1,234", { n: 1234 })).toEqual([]);
		expect(unsupported("1,234", { n: 1.234 })).toEqual([]);
		expect(unsupported("3.142", { pi: 3142 })).toEqual([]);
		expect(unsupported("0.125", { x: 125 })).toEqual(["0.125"]);
	});

	it("finds numbers inside strings of a tool result, such as dates and ranges", () => {
		const tool = { test_range: "2025-01-01..2025-01-30", note: "horizon 40 h" };
		expect(unsupported("tested 2025-01-01 to 2025-01-30 with a 40 h horizon", tool)).toEqual([]);
		expect(unsupported("tested until 2025-02-14", tool)).toEqual(["14"]);
	});

	it("skips tokens glued to letters, markdown list numbers and small integers", () => {
		expect(unsupported("Use TFT-v2 on M1 and a3f9", {})).toEqual([]);
		expect(unsupported("1. fetch\n2) compare\n11. report", {})).toEqual([]);
		expect(unsupported("3 models and 2 rounds", {})).toEqual([]);
		expect(unsupported("3 models", {}, 0)).toEqual(["3"]);
		expect(unsupported("3.5 models and 10%", {})).toEqual(["3.5", "10%"]);
	});

	it("reads exponent notation", () => {
		expect(unsupported("1.5e-7 and 2e3", { a: 0.00000015, b: 2000 })).toEqual([]);
	});
});
