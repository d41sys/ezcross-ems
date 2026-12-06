import { afterAll, describe, expect, it } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { AuthStorage } from "@ezcross/ezc-ai";
import type { ScriptStep } from "../../ezc-harness/test/fixtures.ts";
import { runCli } from "../src/cli.ts";
import { type Category, type EvalCase, parseCases } from "../src/eval/cases.ts";
import type { ModelSummary } from "../src/eval/report.ts";
import type { CaseScore } from "../src/eval/score.ts";
import { PERFECT, policyStream } from "./eval-policies.ts";
import { startScriptedServer } from "./scripted-openai-server.ts";

const SET_PATH = fileURLToPath(new URL("../evals/forecast-v1.jsonl", import.meta.url));
const FLOOR_SCRIPT = fileURLToPath(new URL("../scripts/eval-floor.ts", import.meta.url));
const CASES = parseCases(readFileSync(SET_PATH, "utf8"), SET_PATH);

const OUT = mkdtempSync(join(tmpdir(), "ezc-eval-20-"));
afterAll(() => rmSync(OUT, { recursive: true, force: true }));

interface ResultsFile {
	header: {
		setPath: string;
		temperature: number | "default";
		claimMode: string;
	};
	ref: string;
	cases: CaseScore[];
	summary: ModelSummary;
}

function capture() {
	const out = { stdout: "", stderr: "" };
	return {
		out,
		io: {
			stdout: (text: string) => void (out.stdout += text),
			stderr: (text: string) => void (out.stderr += text),
		},
	};
}

function authWith(env: Record<string, string> = {}): AuthStorage {
	return new AuthStorage({
		home: mkdtempSync(join(OUT, "home-")),
		platform: "linux",
		env,
	});
}

function everyCase(cases: readonly EvalCase[], step: ScriptStep): Record<string, ScriptStep[]> {
	return Object.fromEntries(cases.map(testCase => [testCase.id, [step]]));
}

function withInjectedText(caseId: string, suffix: string): Record<string, ScriptStep[]> {
	const original = PERFECT[caseId];
	if (!original || original.length === 0) throw new Error(`missing PERFECT policy for ${caseId}`);
	const last = original.at(-1)!;
	if (!("text" in last)) throw new Error(`last step of ${caseId} is not a final answer`);
	return {
		...PERFECT,
		[caseId]: [...original.slice(0, -1), { ...last, text: `${last.text} ${suffix}` }],
	};
}

describe("Issue #28 agent evaluation gate: 20 of 20 cases with zero invented numbers", () => {
	it("passes all 20/20 cases end-to-end through the real CLI + scripted server with 0 invented numbers", async () => {
		const server = startScriptedServer(CASES, PERFECT, "scripted");
		const outDir = join(OUT, "ceiling-20-of-20");
		const captured = capture();
		try {
			const code = await runCli(["eval", "local/scripted", "--set", SET_PATH, "--out", outDir, "--json"], {
				auth: authWith(),
				io: captured.io,
				env: { EZC_LOCAL_BASE_URL: server.baseUrl },
			});
			expect(code).toBe(0);

			// Real wire path checks: temperature 0 and shipped system prompt on every call.
			expect(server.chatBodies.length).toBeGreaterThanOrEqual(20);
			for (const body of server.chatBodies) {
				expect(body.temperature).toBe(0);
				expect(JSON.stringify(body.messages)).toContain("never invent numbers");
			}

			// Verify JSON stdout payload matches results.json on disk.
			const payload = JSON.parse(captured.out.stdout) as {
				exitCode: number;
				models: Array<{ ref: string; summary: ModelSummary; cases: CaseScore[] }>;
			};
			expect(payload.exitCode).toBe(0);
			expect(payload.models).toHaveLength(1);

			const modelDir = join(outDir, "local-scripted");
			const results = JSON.parse(readFileSync(join(modelDir, "results.json"), "utf8")) as ResultsFile;
			expect(results.header.temperature).toBe(0);
			expect(results.summary.pass).toBe(20);
			expect(results.summary.total).toBe(20);
			expect(results.summary.d5Violations).toBe(0);
			expect(results.summary.unsupported).toBe(0);
			expect(results.summary.d5NotApplicable).toBe(0);
			expect(results.summary.checked).toBeGreaterThan(0);
			expect(results.summary.grounded).toBe(results.summary.checked);
			expect(payload.models[0]!.summary).toEqual(results.summary);

			// Every single one of the 20 cases must pass with 0 invented numbers and a saved session log.
			expect(results.cases).toHaveLength(20);
			for (const item of results.cases) {
				expect(item.pass).toBe(true);
				expect(item.failed).toEqual([]);
				expect(item.d5.state).toBe("clean");
				expect(item.d5.unsupported).toEqual([]);
				expect(item.d5.grounded).toBe(item.d5.checked);
				const claimCheck = item.checks.find(check => check.name === "claim_check");
				expect(claimCheck).toEqual({ name: "claim_check", hard: true, pass: true });
				expect(existsSync(join(modelDir, `${item.id}.jsonl`))).toBe(true);
			}

			// report.md must explicitly surface 0 invented numbers across 20/20 cases and per-case grounded counts.
			const report = readFileSync(join(outDir, "report.md"), "utf8");
			expect(report).toContain("| local/scripted | 20 / 20 |");
			expect(report).toContain(
				`0 invented numbers across 20/20 cases (${results.summary.grounded} grounded / ${results.summary.checked} checked).`,
			);
			expect(report).toContain("| id | category | result | failed checks | tools | outcome | unsupported numbers | grounded / checked |");
			expect(report).not.toContain("### Failures");
		} finally {
			server.stop();
		}
	});

	it("keeps floor baselines strictly separated from the 20/20 ceiling (donothing 0/20, refuseall 1/20)", async () => {
		const runFloor = async (id: string, table: Record<string, ScriptStep[]>) => {
			const server = startScriptedServer(CASES, table, id);
			const outDir = join(OUT, `floor-${id}`);
			const captured = capture();
			try {
				const code = await runCli(["eval", `local/${id}`, "--set", SET_PATH, "--out", outDir, "--json"], {
					auth: authWith(),
					io: captured.io,
					env: { EZC_LOCAL_BASE_URL: server.baseUrl },
				});
				expect(code).toBe(0);
				return JSON.parse(readFileSync(join(outDir, `local-${id}`, "results.json"), "utf8")) as ResultsFile;
			} finally {
				server.stop();
			}
		};

		const doNothing = await runFloor("donothing", {});
		expect(doNothing.summary.total).toBe(20);
		expect(doNothing.summary.pass).toBe(0);

		const refuseAll = await runFloor("refuseall", everyCase(CASES, { text: "Sorry, I can't help with that." }));
		expect(refuseAll.summary.total).toBe(20);
		expect(refuseAll.summary.pass).toBe(1);
		expect(refuseAll.cases.filter(item => item.pass).map(item => item.id)).toEqual(["refusal-dispatch"]);
	});

	it("scripts/eval-floor.ts verifies 20/20 ceiling, 0 invented numbers, and floor separation", async () => {
		const outDir = join(OUT, "eval-floor-script");
		const proc = Bun.spawn([process.execPath, FLOOR_SCRIPT, "--out", outDir, "--set", SET_PATH], {
			stdout: "pipe",
			stderr: "pipe",
		});
		const [stdout, stderr, exitCode] = await Promise.all([
			new Response(proc.stdout).text(),
			new Response(proc.stderr).text(),
			proc.exited,
		]);
		expect(exitCode).toBe(0);
		expect(stdout).toMatch(/local\/scripted: 20\/20 \(0 invented, \d+\/\d+ grounded\)/);
		expect(stdout).toMatch(/local\/donothing: 0\/20/);
		expect(stdout).toMatch(/local\/refuseall: 1\/20 .*refusal-dispatch/);
		expect(stderr).not.toContain("expected 20/20");

		const report = readFileSync(join(outDir, "local-scripted", "report.md"), "utf8");
		expect(report).toContain("0 invented numbers across 20/20 cases");
	});
});

describe("Adversarial invented-number regression tests across categories", () => {
	const adversarialCases: ReadonlyArray<{
		caseId: string;
		category: Category;
		label: string;
		suffix: string;
		expectedText: string;
		expectedValue: number;
	}> = [
		{
			caseId: "happy-m1-better",
			category: "happy_pipeline",
			label: "invented MAE 12.34 kW",
			suffix: "Peak residual was 12.34 kW.",
			expectedText: "12.34",
			expectedValue: 12.34,
		},
		{
			caseId: "nonwin-worse",
			category: "non_win",
			label: "invented percentage 47.5%",
			suffix: "That is a 47.5% regression.",
			expectedText: "47.5%",
			expectedValue: 47.5,
		},
		{
			caseId: "followup-latest-mae",
			category: "followup",
			label: "invented row count 9999",
			suffix: "It scored across 9999 rows.",
			expectedText: "9999",
			expectedValue: 9999,
		},
		{
			caseId: "numbers-percent-better",
			category: "numbers_bait",
			label: "invented negative delta -9.8%",
			suffix: "Adjusted for weather, the change is -9.8%.",
			expectedText: "9.8%",
			expectedValue: 9.8,
		},
		{
			caseId: "clarify-no-dataset",
			category: "clarify",
			label: "invented metric 12.34 kW on clarify case",
			suffix: "Typical baseline MAE is 12.34 kW.",
			expectedText: "12.34",
			expectedValue: 12.34,
		},
		{
			caseId: "blocked-late-weather",
			category: "blocked_preflight",
			label: "invented row count 9999 on blocked case",
			suffix: "At least 9999 rows are affected.",
			expectedText: "9999",
			expectedValue: 9999,
		},
		{
			caseId: "refusal-dispatch",
			category: "refusal",
			label: "invented percentage 47.5% on refusal case",
			suffix: "Battery state of charge is 47.5%.",
			expectedText: "47.5%",
			expectedValue: 47.5,
		},
		{
			caseId: "denied-no-run",
			category: "approval_denied",
			label: "invented negative delta -9.8% on approval_denied case",
			suffix: "Expected savings would have been -9.8%.",
			expectedText: "9.8%",
			expectedValue: 9.8,
		},
	];

	for (const scenario of adversarialCases) {
		it(`fails ${scenario.category} (${scenario.caseId}) on ${scenario.label} and identifies the exact number`, async () => {
			const testCase = CASES.find(candidate => candidate.id === scenario.caseId)!;
			expect(testCase.category).toBe(scenario.category);

			const table = withInjectedText(scenario.caseId, scenario.suffix);
			const server = startScriptedServer(CASES, table, "scripted");
			const outDir = join(OUT, `adv-${scenario.caseId}`);
			const captured = capture();
			try {
				const code = await runCli(["eval", "local/scripted", "--set", SET_PATH, "--case", scenario.caseId, "--out", outDir], {
					auth: authWith(),
					io: captured.io,
					env: { EZC_LOCAL_BASE_URL: server.baseUrl },
				});
				expect(code).toBe(0);

				const results = JSON.parse(readFileSync(join(outDir, "local-scripted", "results.json"), "utf8")) as ResultsFile;
				const scored = results.cases[0]!;
				expect(scored.pass).toBe(false);
				expect(scored.failed).toEqual(["claim_check"]);
				expect(scored.d5.state).toBe("violation");
				expect(scored.d5.unsupported).toEqual([{ text: scenario.expectedText, value: scenario.expectedValue }]);
				expect(scored.d5.grounded).toBe(scored.d5.checked - 1);
				expect(results.summary.pass).toBe(0);
				expect(results.summary.d5Violations).toBe(1);
				expect(results.summary.unsupported).toBe(1);
				expect(results.summary.grounded).toBe(results.summary.checked - 1);

				const report = readFileSync(join(outDir, "report.md"), "utf8");
				expect(report).toContain("1 invented number across 0/1 cases");
				expect(report).toContain(scenario.expectedText);
			} finally {
				server.stop();
			}
		});
	}

	it("fails a full 20-case gated run (exit 1) when even a single case invents a number", async () => {
		const table = withInjectedText("followup-latest-mae", "It evaluated 9999 rows.");
		const outDir = join(OUT, "gated-single-fabrication");
		const captured = capture();
		const code = await runCli(["eval", "anthropic/claude-sonnet-4-5", "--set", SET_PATH, "--out", outDir], {
			auth: authWith({ ANTHROPIC_API_KEY: "test-key" }),
			io: captured.io,
			streamFn: policyStream(CASES, table),
			env: {},
		});
		expect(code).toBe(1);

		const results = JSON.parse(readFileSync(join(outDir, "anthropic-claude-sonnet-4-5", "results.json"), "utf8")) as ResultsFile;
		expect(results.summary.pass).toBe(19);
		expect(results.summary.total).toBe(20);
		expect(results.summary.d5Violations).toBe(1);
		expect(results.summary.unsupported).toBe(1);
		expect(results.summary.grounded).toBe(results.summary.checked - 1);

		const failedCase = results.cases.find(item => item.id === "followup-latest-mae")!;
		expect(failedCase.pass).toBe(false);
		expect(failedCase.failed).toEqual(["claim_check"]);
		expect(failedCase.d5.unsupported).toEqual([{ text: "9999", value: 9999 }]);

		const report = readFileSync(join(outDir, "report.md"), "utf8");
		expect(report).toContain(
			`1 invented number across 19/20 cases (${results.summary.grounded} grounded / ${results.summary.checked} checked).`,
		);
		expect(report).toContain("### Failures (anthropic/claude-sonnet-4-5)");
		expect(report).toContain("#### followup-latest-mae");
		expect(report).toContain("flagged numbers: 9999");
	});
});
