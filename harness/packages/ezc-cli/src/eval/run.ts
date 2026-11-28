/**
 * Runs eval cases (architecture §7.6): per case a fresh in-process session over a fresh
 * fixture world, a pinned temperature (default 0), the shipped extensions and system prompt. Cases run one
 * after another (one local GPU); a case timeout aborts the session and fails the case.
 *
 * In-process session instead of an RPC subprocess, as omp's edit benchmark does
 * (`packages/typescript-edit-benchmark/src/in-process-client.ts`); rewritten for ezc-cli.
 */

import { existsSync, rmSync } from "node:fs";
import { join } from "node:path";
import type { Model, StreamFn } from "@ezcross/ezc-ai";
import {
	type Approver,
	type Asker,
	type ClaimCheckMode,
	createBackendClient,
	type QuestionRequest,
	SessionLog,
} from "@ezcross/ezc-harness";
import { createCliSession } from "../session-factory.ts";
import type { EvalCase } from "./cases.ts";
import { type CaseScore, score, transcriptOf } from "./score.ts";
import { buildWorld } from "./worlds.ts";

export interface ModelUnderTest {
	/** `provider/id` as given on the command line. */
	ref: string;
	model: Model;
	apiKey: string;
}

export interface RunCaseOptions {
	subject: ModelUnderTest;
	testCase: EvalCase;
	/** Where the session log (the case transcript) is written. */
	sessionFile: string;
	/** The provider stream; the runner pins `temperature` on top of it. */
	stream: StreamFn;
	/** Sampling temperature for every model call; default 0 (deterministic regression runs); `"default"` sends none, as production does. */
	temperature?: EvalTemperature;
	claimMode?: ClaimCheckMode;
	/** Seconds before the session is aborted. */
	timeoutSeconds: number;
}

/** The case's approvals: all or none, recorded as `eval:approve` / `eval:deny`; never stdin. */
export function evalApprover(approve: EvalCase["approve"]): Approver {
	return async () =>
		approve === "all"
			? { approved: true, approver: "eval:approve" }
			: { approved: false, approver: "eval:deny", reason: "the eval case declines every approval" };
}

/** Feeds `answers` to `ask_user` in order; a question with no scripted answer is cancelled. */
export function scriptedAsker(answers: readonly string[] = []): Asker {
	const queue = [...answers];
	return async (request: QuestionRequest) => {
		const reply = queue.shift();
		if (reply === undefined) return { cancelled: true };
		const option = request.options.find(candidate => candidate.label.toLowerCase() === reply.toLowerCase());
		return option ? { selected: option.label, answeredBy: "eval:script" } : { custom: reply, answeredBy: "eval:script" };
	};
}

/** A pinned sampling temperature, or `"default"`: send none and let the provider decide (production). */
export type EvalTemperature = number | "default";

/** Wrap a stream so every model call samples at `temperature`. */
export function atTemperature(stream: StreamFn, temperature: number): StreamFn {
	return (model, context, options) => stream(model, context, { ...options, temperature });
}

export async function runCase(options: RunCaseOptions): Promise<CaseScore> {
	const { subject, testCase, sessionFile } = options;
	const world = buildWorld(testCase.world);
	// The case owns its transcript file; a re-run into the same directory replaces it.
	if (existsSync(sessionFile)) rmSync(sessionFile);
	// Fake clock: the pipeline's wait timeouts resolve at once and a run never really sleeps.
	let clock = 0;
	const session = await createCliSession({
		model: subject.model,
		apiKey: subject.apiKey,
		streamFn: options.temperature === "default" ? options.stream : atTemperature(options.stream, options.temperature ?? 0),
		sessionFile,
		backend: createBackendClient({ baseUrl: world.baseUrl, token: "eval", fetch: world.fetch }),
		toolDeps: {
			sleep: async ms => {
				clock += ms;
			},
			now: () => clock,
		},
		audit: false,
		claimMode: options.claimMode,
		approver: evalApprover(testCase.approve),
		asker: scriptedAsker(testCase.answers),
	});

	const started = Date.now();
	let timedOut = false;
	let error: string | undefined;
	const timer = setTimeout(() => {
		timedOut = true;
		session.abort();
	}, options.timeoutSeconds * 1000);
	try {
		await session.prompt(testCase.prompt);
	} catch (caught) {
		error = caught instanceof Error ? caught.message : String(caught);
	} finally {
		clearTimeout(timer);
		await session.close();
	}

	const entries = SessionLog.open(sessionFile).entries;
	return score(testCase, transcriptOf(entries), entries, world.requests, { wallMs: Date.now() - started, timedOut, error });
}

/** File name of a model's directory under the output dir: `anthropic/claude-sonnet-4-5` -> `anthropic-claude-sonnet-4-5`. */
export function modelSlug(ref: string): string {
	return ref.replace(/[^A-Za-z0-9._-]+/g, "-");
}

export function caseFile(outDir: string, ref: string, caseId: string): string {
	return join(outDir, modelSlug(ref), `${caseId}.jsonl`);
}
