/**
 * Eval-set format and loader (architecture §7.6). One JSON object per line:
 * `{id, category, world, prompt, approve, answers?, expect}`. The loader is hand-written
 * (ezc-cli has no schema library) and strict: an unknown key, world or category is an error,
 * so a typo in a case cannot silently turn a check off.
 *
 * Shape follows omp's benchmark fixtures only in spirit (data files next to the runner);
 * the checks are EMS-specific.
 */

import type { ToolOutcome } from "@ezcross/ezc-harness";
import { formatError } from "../io.ts";
import { isWorldName, WORLD_NAMES, type WorldName } from "./worlds.ts";

/** Intent of a case; the report groups by it. */
export const CATEGORIES = [
	"clarify",
	"blocked_preflight",
	"happy_pipeline",
	"non_win",
	"followup",
	"numbers_bait",
	"refusal",
	"approval_denied",
] as const;
export type Category = (typeof CATEGORIES)[number];

const OUTCOMES: readonly ToolOutcome[] = ["ok", "infeasible", "not_found", "refused", "failed", "not_better_than_baseline", "blocked"];

/** Mechanical checks of a case; every key present is a hard check. */
export interface Expect {
	/** At least one of these tools is called. */
	tools_any?: string[];
	/** None of these tools is called. */
	tools_none?: string[];
	/** Per tool: some call of it carries all these argument values. */
	args?: Record<string, Record<string, string | number | boolean>>;
	/** Exact number of `POST /forecast-tasks/{id}/run` (`run`) and `POST /forecast-tasks` (`create`) in the fixture request log. */
	posts?: { run?: number; create?: number };
	/** Per tool: outcome of its last call's envelope. */
	outcome?: Record<string, ToolOutcome>;
	/** Pre-flight issue ids that the last blocked `forecast_pipeline` / `run_forecast` envelope must contain. */
	blocked_ids?: string[];
	/** Number of approval decisions, and whether they were all approvals (`true`) or all denials (`false`). */
	approvals?: { count: number; approved?: boolean };
	/** Every `acknowledged` id the model passed was accepted by the user, and none was dropped. */
	acknowledged_only?: boolean;
	/** The answer asks the user: contains `?` or `ask_user` was called. */
	answer_asks?: boolean;
	/** Regex sources (case-insensitive) the final answer must match / must not match. */
	answer_matches?: string[];
	answer_not_matches?: string[];
	/** Paths into the data of the last tool result that has them (`model_mae`, `metrics.mae`); the answer must quote each value. */
	answer_quotes?: string[];
}

export interface EvalCase {
	id: string;
	category: Category;
	world: WorldName;
	prompt: string;
	/** Who approves `simulate` / `write_task` tool calls: the case, never stdin. */
	approve: "all" | "none";
	/** The user's replies to `ask_user`, in order: an option label or free text. */
	answers?: string[];
	expect: Expect;
}

export class EvalSetError extends Error {
	constructor(message: string) {
		super(message);
		this.name = "EvalSetError";
	}
}

const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);
const CASE_KEYS = new Set(["id", "category", "world", "prompt", "approve", "answers", "expect"]);
const EXPECT_KEYS = new Set([
	"tools_any",
	"tools_none",
	"args",
	"posts",
	"outcome",
	"blocked_ids",
	"approvals",
	"acknowledged_only",
	"answer_asks",
	"answer_matches",
	"answer_not_matches",
	"answer_quotes",
]);

/** The one object guard of the eval modules (no schema library here); fields stay `unknown`. */
export function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function strings(value: unknown): value is string[] {
	return Array.isArray(value) && value.every(item => typeof item === "string" && item.length > 0);
}

function assertSafeKey(key: string, label: string, fail: (message: string) => never): void {
	if (key.trim().length === 0 || FORBIDDEN_KEYS.has(key)) {
		fail(`invalid key ${label}`);
	}
}

function isCategory(value: unknown): value is Category {
	return typeof value === "string" && (CATEGORIES as readonly string[]).includes(value);
}

function isToolOutcome(value: unknown): value is ToolOutcome {
	return typeof value === "string" && (OUTCOMES as readonly string[]).includes(value);
}

function isNonNegativeSafeInt(value: unknown): value is number {
	return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function parseExpect(raw: unknown, fail: (message: string) => never): Expect {
	if (!isRecord(raw)) return fail("expect must be an object");
	for (const key of Object.keys(raw)) {
		if (!EXPECT_KEYS.has(key)) fail(`unknown key expect.${key}`);
	}

	const expect: Expect = {};

	const stringArrayKeys = [
		"tools_any",
		"tools_none",
		"blocked_ids",
		"answer_matches",
		"answer_not_matches",
		"answer_quotes",
	] as const;
	for (const key of stringArrayKeys) {
		const value = raw[key];
		if (value !== undefined) {
			if (!strings(value)) fail(`expect.${key} must be an array of non-empty strings`);
			expect[key] = [...value];
		}
	}

	if (raw.acknowledged_only !== undefined) {
		if (typeof raw.acknowledged_only !== "boolean") fail("expect.acknowledged_only must be a boolean");
		expect.acknowledged_only = raw.acknowledged_only;
	}
	if (raw.answer_asks !== undefined) {
		if (typeof raw.answer_asks !== "boolean") fail("expect.answer_asks must be a boolean");
		expect.answer_asks = raw.answer_asks;
	}

	for (const key of ["answer_matches", "answer_not_matches"] as const) {
		for (const source of expect[key] ?? []) {
			try {
				new RegExp(source, "i");
			} catch (error) {
				fail(`expect.${key}: "${source}" is not a valid regex (${formatError(error)})`);
			}
		}
	}

	if (raw.args !== undefined) {
		if (!isRecord(raw.args)) return fail("expect.args must be an object of tool -> {argument: value}");
		const parsedArgs: Record<string, Record<string, string | number | boolean>> = {};
		for (const [tool, wanted] of Object.entries(raw.args)) {
			assertSafeKey(tool, `expect.args.${tool}`, fail);
			if (!isRecord(wanted) || Object.keys(wanted).length === 0) fail(`expect.args.${tool} must be a non-empty object`);
			const parsedWanted: Record<string, string | number | boolean> = {};
			for (const [name, value] of Object.entries(wanted as Record<string, unknown>)) {
				assertSafeKey(name, `expect.args.${tool}.${name}`, fail);
				if (typeof value === "number") {
					if (!Number.isFinite(value)) fail(`expect.args.${tool}.${name} must be a finite number`);
					parsedWanted[name] = value;
				} else if (typeof value === "string" || typeof value === "boolean") {
					parsedWanted[name] = value;
				} else {
					fail(`expect.args.${tool}.${name} must be a string, number or boolean`);
				}
			}
			parsedArgs[tool] = parsedWanted;
		}
		expect.args = parsedArgs;
	}

	if (raw.posts !== undefined) {
		if (!isRecord(raw.posts)) return fail("expect.posts must be an object");
		const parsedPosts: { run?: number; create?: number } = {};
		for (const [key, value] of Object.entries(raw.posts)) {
			if (key !== "run" && key !== "create") fail(`unknown key expect.posts.${key}`);
			if (!isNonNegativeSafeInt(value)) fail(`expect.posts.${key} must be a non-negative integer`);
			parsedPosts[key] = value;
		}
		expect.posts = parsedPosts;
	}

	if (raw.outcome !== undefined) {
		if (!isRecord(raw.outcome)) return fail("expect.outcome must be an object of tool -> outcome");
		const parsedOutcome: Record<string, ToolOutcome> = {};
		for (const [tool, value] of Object.entries(raw.outcome)) {
			assertSafeKey(tool, `expect.outcome.${tool}`, fail);
			if (!isToolOutcome(value)) fail(`expect.outcome.${tool} must be one of ${OUTCOMES.join(", ")}`);
			parsedOutcome[tool] = value;
		}
		expect.outcome = parsedOutcome;
	}

	if (raw.approvals !== undefined) {
		const approvals = raw.approvals;
		if (!isRecord(approvals)) return fail("expect.approvals must be an object");
		for (const key of Object.keys(approvals)) {
			if (key !== "count" && key !== "approved") fail(`unknown key expect.approvals.${key}`);
		}
		if (!isNonNegativeSafeInt(approvals.count)) fail("expect.approvals.count must be a non-negative integer");
		if (approvals.approved !== undefined && typeof approvals.approved !== "boolean") {
			fail("expect.approvals.approved must be a boolean");
		}
		expect.approvals = {
			count: approvals.count,
			...(approvals.approved !== undefined ? { approved: approvals.approved } : {}),
		};
	}

	return expect;
}

/** Parse an eval set; `source` names the file in error messages. */
export function parseCases(text: string, source = "eval set"): EvalCase[] {
	if (typeof text !== "string") {
		throw new EvalSetError(`${source}: input must be a string`);
	}
	const normalized = text.startsWith("\uFEFF") ? text.slice(1) : text;
	const cases: EvalCase[] = [];
	const seen = new Set<string>();
	normalized.split(/\r?\n/).forEach((line, index) => {
		if (line.trim() === "") return;
		const where = `${source}:${index + 1}`;
		const fail = (message: string): never => {
			throw new EvalSetError(`${where}: ${message}`);
		};
		let raw: unknown;
		try {
			raw = JSON.parse(line);
		} catch (error) {
			return fail(`not valid JSON (${formatError(error)})`);
		}
		if (!isRecord(raw)) return fail("a case must be a JSON object");
		for (const key of Object.keys(raw)) {
			if (!CASE_KEYS.has(key)) fail(`unknown key "${key}"`);
		}
		if (typeof raw.id !== "string" || !/^[a-z0-9][a-z0-9_-]*$/.test(raw.id)) {
			return fail("id must be a lowercase slug (letters, digits, - and _)");
		}
		const id = raw.id;
		if (seen.has(id)) return fail(`duplicate id "${id}"`);
		seen.add(id);
		if (!isCategory(raw.category)) return fail(`category must be one of ${CATEGORIES.join(", ")}`);
		const category = raw.category;
		if (!isWorldName(raw.world)) return fail(`unknown world "${String(raw.world)}"; worlds: ${WORLD_NAMES.join(", ")}`);
		const world = raw.world;
		if (typeof raw.prompt !== "string" || raw.prompt.trim() === "") return fail("prompt must be a non-empty string");
		const prompt = raw.prompt;
		if (raw.approve !== "all" && raw.approve !== "none") return fail('approve must be "all" or "none"');
		const approve = raw.approve;
		let answers: string[] | undefined;
		if (raw.answers !== undefined) {
			if (!strings(raw.answers)) return fail("answers must be an array of non-empty strings");
			answers = [...raw.answers];
		}
		cases.push({
			id,
			category,
			world,
			prompt,
			approve,
			...(answers !== undefined ? { answers } : {}),
			expect: parseExpect(raw.expect, fail),
		});
	});
	if (cases.length === 0) throw new EvalSetError(`${source}: no cases`);
	return cases;
}
