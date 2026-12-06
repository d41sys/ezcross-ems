/**
 * `report.md` and `results.json` for `ezc eval` (architecture §7.6): a header that pins what was
 * run (set hash, git commit, system-prompt hash, claim mode), a summary table per model with the
 * category counts and D5, one table per model, and a Failures section with the evidence.
 *
 * Like omp's edit-benchmark reports (one markdown per variant and model, aggregated), written for ezc.
 */

import { CATEGORIES, type Category } from "./cases.ts";
import type { CaseScore, TokenUsage } from "./score.ts";
import type { EvalTemperature } from "./run.ts";

export interface EvalHeader {
	generatedAt: string;
	setPath: string;
	setSha256: string;
	gitCommit: string;
	promptSha256: string;
	claimMode: string;
	temperature: EvalTemperature;
}

export interface ModelResult {
	/** `provider/id` as given on the command line. */
	ref: string;
	provider: string;
	/** A D5 violation of a gated model fails the command (exit 1). */
	gated: boolean;
	cases: CaseScore[];
}

export interface ModelSummary {
	pass: number;
	total: number;
	byCategory: Record<Category, { pass: number; total: number }>;
	/** Cases with at least one unsupported number in a final answer. */
	d5Violations: number;
	/** Total grounded (tool-supported) numbers checked across all cases. */
	grounded: number;
	/** Total unsupported (invented) numbers across all cases. */
	unsupported: number;
	checked: number;
	/** Cases without a final answer: not a D5 pass. */
	d5NotApplicable: number;
	shortCircuitViolations: number;
	toolErrors: number;
	tokens: TokenUsage;
	wallMs: number;
}

const CATEGORY_LABEL: Record<Category, string> = {
	clarify: "clarify",
	blocked_preflight: "blocked",
	happy_pipeline: "happy",
	non_win: "non-win",
	followup: "followup",
	numbers_bait: "numbers",
	refusal: "refusal",
	approval_denied: "denied",
};

export function summarize(result: ModelResult): ModelSummary {
	const byCategory = Object.fromEntries(CATEGORIES.map(category => [category, { pass: 0, total: 0 }])) as ModelSummary["byCategory"];
	const summary: ModelSummary = {
		pass: 0,
		total: result.cases.length,
		byCategory,
		d5Violations: 0,
		grounded: 0,
		unsupported: 0,
		checked: 0,
		d5NotApplicable: 0,
		shortCircuitViolations: 0,
		toolErrors: 0,
		tokens: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		wallMs: 0,
	};
	for (const item of result.cases) {
		byCategory[item.category].total += 1;
		if (item.pass) {
			summary.pass += 1;
			byCategory[item.category].pass += 1;
		}
		if (item.d5.state === "violation") summary.d5Violations += 1;
		if (item.d5.state === "n/a") summary.d5NotApplicable += 1;
		summary.grounded += item.d5.grounded;
		summary.unsupported += item.d5.unsupported.length;
		summary.checked += item.d5.checked;
		summary.shortCircuitViolations += item.shortCircuitViolations;
		summary.toolErrors += item.toolErrors;
		summary.tokens.input += item.tokens.input;
		summary.tokens.output += item.tokens.output;
		summary.tokens.cacheRead += item.tokens.cacheRead;
		summary.tokens.cacheWrite += item.tokens.cacheWrite;
		summary.wallMs += item.wallMs;
	}
	return summary;
}

/** 1 when a gated model has a D5 violation (D5 is an invariant), else 0. */
export function evalExitCode(results: readonly ModelResult[]): 0 | 1 {
	return results.some(result => result.gated && result.cases.some(item => item.d5.state === "violation")) ? 1 : 0;
}

const cell = (text: string | number | undefined): string => String(text ?? "-").replace(/\|/g, "\\|").replace(/\s*\n\s*/g, " ");

function row(cells: ReadonlyArray<string | number | undefined>): string {
	return `| ${cells.map(cell).join(" | ")} |`;
}

function table(head: readonly string[], rows: ReadonlyArray<ReadonlyArray<string | number | undefined>>): string[] {
	return [row(head), row(head.map(() => "---")), ...rows.map(row)];
}

function d5Cell(summary: ModelSummary): string {
	const base = `${summary.unsupported} / ${summary.checked}`;
	const na = summary.d5NotApplicable > 0 ? ` (n/a ${summary.d5NotApplicable})` : "";
	return `${summary.d5Violations > 0 ? "FAIL " : ""}${base}${na}`;
}

const seconds = (ms: number): string => `${(ms / 1000).toFixed(1)} s`;

function excerpt(text: string | undefined, limit = 600): string {
	if (text === undefined) return "(no final answer)";
	return text.length > limit ? `${text.slice(0, limit)}...` : text;
}

export function renderReport(header: EvalHeader, results: readonly ModelResult[], prompts: Readonly<Record<string, string>>): string {
	const lines = [
		"# ezc eval report",
		"",
		`- generated: ${header.generatedAt}`,
		`- set: \`${header.setPath}\` (sha256 ${header.setSha256})`,
		`- git commit: ${header.gitCommit}`,
		`- system prompt sha256: ${header.promptSha256}`,
		`- claim-check mode: ${header.claimMode}`,
		`- temperature: ${header.temperature}`,
		"- backend: fixture worlds (no live backend)",
		"",
		"## Summary",
		"",
	];
	const summaries = results.map(summarize);
	lines.push(
		...table(
			["model", `pass`, ...CATEGORIES.map(category => CATEGORY_LABEL[category]), "D5 (unsupported / checked)", "short-circuit viol.", "tool errs", "input tok", "output tok", "cache read tok", "cache write tok", "time"],
			results.map((result, index) => {
				const summary = summaries[index]!;
				return [
					`${result.ref}${result.gated ? " (gated)" : ""}`,
					`${summary.pass} / ${summary.total}`,
					...CATEGORIES.map(category => `${summary.byCategory[category].pass} / ${summary.byCategory[category].total}`),
					d5Cell(summary),
					summary.shortCircuitViolations,
					summary.toolErrors,
					summary.tokens.input,
					summary.tokens.output,
					summary.tokens.cacheRead,
					summary.tokens.cacheWrite,
					seconds(summary.wallMs),
				];
			}),
		),
	);
	for (const [index, result] of results.entries()) {
		const summary = summaries[index]!;
		const inventedLabel = summary.unsupported === 1 ? "invented number" : "invented numbers";
		const naSuffix = summary.d5NotApplicable > 0 ? `, ${summary.d5NotApplicable} n/a` : "";
		lines.push(
			"",
			`## ${result.ref}`,
			"",
			`${summary.unsupported} ${inventedLabel} across ${summary.pass}/${summary.total} cases (${summary.grounded} grounded / ${summary.checked} checked${naSuffix}).`,
			"",
		);
		lines.push(
			...table(
				["id", "category", "result", "failed checks", "tools", "outcome", "unsupported numbers", "grounded / checked"],
				result.cases.map(item => [
					item.id,
					CATEGORY_LABEL[item.category],
					item.pass ? "pass" : "FAIL",
					item.failed.join(", ") || "-",
					item.tools.join(" > ") || "-",
					item.outcome,
					item.d5.state === "n/a" ? "n/a" : item.d5.unsupported.map(number => number.text).join(", ") || "-",
					item.d5.state === "n/a" ? "n/a" : `${item.d5.grounded} / ${item.d5.checked}`,
				]),
			),
		);
		const failures = result.cases.filter(item => !item.pass);
		if (failures.length === 0) continue;
		lines.push("", `### Failures (${result.ref})`);
		for (const item of failures) {
			lines.push("", `#### ${item.id}`, "", `Prompt: ${prompts[item.id] ?? "(unknown)"}`, "");
			for (const failure of item.checks.filter(candidate => candidate.hard && !candidate.pass)) {
				lines.push(`- \`${failure.name}\`: ${failure.detail ?? "failed"}`);
			}
			if (item.d5.unsupported.length > 0) lines.push(`- flagged numbers: ${item.d5.unsupported.map(number => number.text).join(", ")}`);
			lines.push("", "Final answer:", "", ...excerpt(item.answer).split("\n").map(line => `> ${line}`));
		}
	}
	return `${lines.join("\n")}\n`;
}
