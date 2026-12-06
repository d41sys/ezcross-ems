/**
 * `ezc eval <provider/id>... [--set file] [--case id,id] [--out dir] [--claim-mode warn|block]
 * [--case-timeout s] [--temperature t] [--json]` (architecture §7.6, D4 and D5).
 *
 * Design adapted from oh-my-pi (omp) `if-bench` (packages/coding-agent/src/commands/if-bench.ts):
 * positional model selectors, `--temperature` (default 0), injectable dependencies, `--json`. Departures,
 * listed in the PR: rule-based scoring over tool traces instead of model grading, fixture
 * backend instead of a repo checkout, sequential cases (no `--par`), exit code driven by D5.
 * MIT License Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc. Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 *
 * Exit codes: 0 ran; 1 a gated model (provider `anthropic`) has a D5 violation, or bad usage;
 * 2 a model cannot be resolved (unknown, no key, local server down).
 */

import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { type AuthStorage, type FetchLike, type StreamFn, streamSimple } from "@ezcross/ezc-ai";
import { flagString } from "./args.ts";
import { type CaseScore } from "./eval/score.ts";
import { type EvalCase, EvalSetError, parseCases } from "./eval/cases.ts";
import { type EvalHeader, evalExitCode, type ModelResult, renderReport, summarize } from "./eval/report.ts";
import { caseFile, type EvalTemperature, type ModelUnderTest, modelSlug, runCase } from "./eval/run.ts";
import type { Io } from "./io.ts";
import { resolveModelOrExit } from "./models-cmd.ts";
import { DEFAULT_SYSTEM_PROMPT } from "./session-factory.ts";

/** The provider whose D5 violations fail the command (user, 2026-10-28: the Claude model). */
export const GATED_PROVIDER = "anthropic";

const DEFAULT_CASE_TIMEOUT_SECONDS = 180;
const DEFAULT_SET = fileURLToPath(new URL("../evals/forecast-v1.jsonl", import.meta.url));
const DEFAULT_RUNS_DIR = fileURLToPath(new URL("../../../evals/runs", import.meta.url));

export interface EvalCommandOptions {
	/** Positional `provider/id` refs. */
	models: readonly string[];
	flags: Record<string, string | true>;
	auth: AuthStorage;
	io: Io;
	env?: Record<string, string | undefined>;
	fetch?: FetchLike;
	/** Replaces the provider stream for every model (tests); the model passed in tells them apart. */
	streamFn?: StreamFn;
	now?: () => Date;
	/** Git commit of the code under test; default `git rev-parse` next to this package. */
	gitCommit?: () => string;
}

function sha256(data: string | Uint8Array): string {
	return createHash("sha256").update(data).digest("hex");
}

function defaultGitCommit(): string {
	const cwd = dirname(fileURLToPath(import.meta.url));
	try {
		const head = Bun.spawnSync(["git", "rev-parse", "--short=12", "HEAD"], { cwd });
		if (head.exitCode !== 0) return "unknown";
		const dirty = Bun.spawnSync(["git", "status", "--porcelain", "--", "."], { cwd }).stdout.toString().trim() !== "";
		return head.stdout.toString().trim() + (dirty ? "+dirty" : "");
	} catch {
		return "unknown";
	}
}

function selectCases(all: readonly EvalCase[], filter: string | undefined): EvalCase[] | string {
	if (filter === undefined) return [...all];
	const wanted = filter.split(",").map(id => id.trim()).filter(Boolean);
	const unknown = wanted.filter(id => !all.some(candidate => candidate.id === id));
	if (unknown.length > 0) return `Unknown case ${unknown.join(", ")}. Cases: ${all.map(candidate => candidate.id).join(", ")}`;
	return all.filter(candidate => wanted.includes(candidate.id));
}

export async function runEvalCommand(options: EvalCommandOptions): Promise<number> {
	const { io, flags } = options;
	if (options.models.length === 0) {
		io.stderr("Usage: ezc eval <provider/id>... [--set file] [--case id,id] [--out dir] [--claim-mode warn|block] [--case-timeout s] [--temperature t|default] [--json]\n");
		return 1;
	}
	const claimMode = flagString(flags, "claim-mode") ?? "warn";
	if (claimMode !== "warn" && claimMode !== "block") {
		io.stderr(`--claim-mode must be warn or block, got "${claimMode}"\n`);
		return 1;
	}
	const timeoutText = flagString(flags, "case-timeout");
	const timeoutSeconds = timeoutText === undefined ? DEFAULT_CASE_TIMEOUT_SECONDS : Number(timeoutText);
	if (!Number.isFinite(timeoutSeconds) || timeoutSeconds <= 0) {
		io.stderr(`--case-timeout must be a positive number of seconds, got "${timeoutText}"\n`);
		return 1;
	}
	// A bare or negative value (`--temperature -1` parses as a bare flag) must fail, not fall back to 0.
	// `default` sends no temperature, as production does (the provider's own default applies).
	const temperatureText = flags.temperature === undefined ? undefined : String(flags.temperature);
	const temperature: EvalTemperature =
		temperatureText === undefined ? 0 : temperatureText === "default" ? "default" : temperatureText.trim() === "" ? Number.NaN : Number(temperatureText);
	if (temperature !== "default" && (!Number.isFinite(temperature) || temperature < 0)) {
		io.stderr(`--temperature must be a number >= 0 or "default", got "${temperatureText}"\n`);
		return 1;
	}

	const setPath = flagString(flags, "set") ?? DEFAULT_SET;
	let setBytes: Uint8Array;
	let cases: EvalCase[];
	try {
		setBytes = readFileSync(setPath);
		const parsed = parseCases(new TextDecoder().decode(setBytes), setPath);
		const selected = selectCases(parsed, flagString(flags, "case"));
		if (typeof selected === "string") {
			io.stderr(`${selected}\n`);
			return 1;
		}
		cases = selected;
	} catch (error) {
		io.stderr(`${error instanceof EvalSetError ? error.message : `Cannot read the eval set ${setPath}: ${error instanceof Error ? error.message : String(error)}`}\n`);
		return 1;
	}

	// Resolve every model before the first case: a missing key must not surface after an hour of runs.
	const subjects: ModelUnderTest[] = [];
	for (const ref of options.models) {
		const resolved = await resolveModelOrExit(ref, options.auth, io, { env: options.env, fetch: options.fetch });
		if ("exitCode" in resolved) return 2;
		subjects.push({ ref, model: resolved.model, apiKey: resolved.apiKey });
	}

	const now = (options.now ?? (() => new Date()))();
	const outDir = flagString(flags, "out") ?? join(DEFAULT_RUNS_DIR, now.toISOString().replace(/[:.]/g, "-"));
	const header: EvalHeader = {
		generatedAt: now.toISOString(),
		setPath,
		setSha256: sha256(setBytes),
		gitCommit: (options.gitCommit ?? defaultGitCommit)(),
		promptSha256: sha256(DEFAULT_SYSTEM_PROMPT),
		claimMode,
		temperature,
	};

	const results: ModelResult[] = [];
	for (const subject of subjects) {
		const stream: StreamFn =
			options.streamFn ?? ((model, context, streamOptions) => streamSimple(model, context, { ...streamOptions, apiKey: subject.apiKey, fetch: options.fetch }));
		const scored: CaseScore[] = [];
		for (const testCase of cases) {
			let item: CaseScore;
			try {
				item = await runCase({ subject, testCase, sessionFile: caseFile(outDir, subject.ref, testCase.id), stream, claimMode, timeoutSeconds, temperature });
			} catch (error) {
				io.stderr(`${subject.ref} ${testCase.id}: could not run the case: ${error instanceof Error ? error.message : String(error)}\n`);
				return 1;
			}
			scored.push(item);
			io.stderr(`${subject.ref} ${testCase.id}: ${item.pass ? "pass" : `FAIL (${item.failed.join(", ")})`}\n`);
		}
		const result: ModelResult = { ref: subject.ref, provider: subject.model.provider, gated: subject.model.provider === GATED_PROVIDER, cases: scored };
		results.push(result);
		const dir = join(outDir, modelSlug(subject.ref));
		mkdirSync(dir, { recursive: true });
		writeFileSync(join(dir, "results.json"), `${JSON.stringify({ header, ...result, summary: summarize(result) }, null, 2)}\n`);
	}

	const prompts = Object.fromEntries(cases.map(testCase => [testCase.id, testCase.prompt]));
	writeFileSync(join(outDir, "report.md"), renderReport(header, results, prompts));
	const exitCode = evalExitCode(results);

	if (flags.json === true) {
		io.stdout(`${JSON.stringify({ header, outDir, exitCode, models: results.map(result => ({ ...result, summary: summarize(result) })) })}\n`);
	} else {
		for (const result of results) {
			const summary = summarize(result);
			io.stdout(`${result.ref}: ${summary.pass}/${summary.total} passed, D5 ${summary.unsupported}/${summary.checked} unsupported (${summary.grounded} grounded)${result.gated && summary.d5Violations > 0 ? " (gated: exit 1)" : ""}\n`);
		}
		io.stdout(`Report: ${join(outDir, "report.md")}\n`);
	}
	return exitCode;
}
