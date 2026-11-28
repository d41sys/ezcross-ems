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

const OUTCOMES: readonly ToolOutcome[] = ["ok", "infeasible", "failed", "not_better_than_baseline", "blocked"];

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

const keysOf = (keys: readonly string[]): Record<string, true> => Object.fromEntries(keys.map(key => [key, true as const]));

const CASE_KEYS = keysOf(["id", "category", "world", "prompt", "approve", "answers", "expect"]);
const EXPECT_KEYS = keysOf([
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

function parseExpect(raw: unknown, fail: (message: string) => never): Expect {
	if (!isRecord(raw)) return fail("expect must be an object");
	for (const key of Object.keys(raw)) if (!Object.hasOwn(EXPECT_KEYS, key)) fail(`unknown key expect.${key}`);
	for (const key of ["tools_any", "tools_none", "blocked_ids", "answer_matches", "answer_not_matches", "answer_quotes"]) {
		if (raw[key] !== undefined && !strings(raw[key])) fail(`expect.${key} must be an array of non-empty strings`);
	}
	for (const key of ["acknowledged_only", "answer_asks"]) {
		if (raw[key] !== undefined && typeof raw[key] !== "boolean") fail(`expect.${key} must be a boolean`);
	}
	for (const key of ["answer_matches", "answer_not_matches"]) {
		for (const source of (raw[key] as string[] | undefined) ?? []) {
			try {
				new RegExp(source, "i");
			} catch {
				fail(`expect.${key}: "${source}" is not a valid regex`);
			}
		}
	}
	if (raw.args !== undefined) {
		if (!isRecord(raw.args)) fail("expect.args must be an object of tool -> {argument: value}");
		for (const [tool, wanted] of Object.entries(raw.args as Record<string, unknown>)) {
			if (!isRecord(wanted) || Object.keys(wanted).length === 0) fail(`expect.args.${tool} must be a non-empty object`);
			for (const [name, value] of Object.entries(wanted as Record<string, unknown>)) {
				if (!["string", "number", "boolean"].includes(typeof value)) fail(`expect.args.${tool}.${name} must be a string, number or boolean`);
			}
		}
	}
	if (raw.posts !== undefined) {
		if (!isRecord(raw.posts)) return fail("expect.posts must be an object");
		for (const [key, value] of Object.entries(raw.posts)) {
			if (key !== "run" && key !== "create") fail(`unknown key expect.posts.${key}`);
			if (!Number.isInteger(value) || (value as number) < 0) fail(`expect.posts.${key} must be a non-negative integer`);
		}
	}
	if (raw.outcome !== undefined) {
		if (!isRecord(raw.outcome)) return fail("expect.outcome must be an object of tool -> outcome");
		for (const [tool, value] of Object.entries(raw.outcome)) {
			if (!OUTCOMES.includes(value as ToolOutcome)) fail(`expect.outcome.${tool} must be one of ${OUTCOMES.join(", ")}`);
		}
	}
	if (raw.approvals !== undefined) {
		const approvals = raw.approvals;
		if (!isRecord(approvals)) return fail("expect.approvals must be an object");
		for (const key of Object.keys(approvals)) if (key !== "count" && key !== "approved") fail(`unknown key expect.approvals.${key}`);
		if (!Number.isInteger(approvals.count) || (approvals.count as number) < 0) fail("expect.approvals.count must be a non-negative integer");
		if (approvals.approved !== undefined && typeof approvals.approved !== "boolean") fail("expect.approvals.approved must be a boolean");
	}
	return raw as Expect;
}

/** Parse an eval set; `source` names the file in error messages. */
export function parseCases(text: string, source = "eval set"): EvalCase[] {
	const cases: EvalCase[] = [];
	const seen = new Set<string>();
	text.split("\n").forEach((line, index) => {
		if (line.trim() === "") return;
		const where = `${source}:${index + 1}`;
		const fail = (message: string): never => {
			throw new EvalSetError(`${where}: ${message}`);
		};
		let raw: unknown;
		try {
			raw = JSON.parse(line);
		} catch {
			return fail("not valid JSON");
		}
		if (!isRecord(raw)) return fail("a case must be a JSON object");
		for (const key of Object.keys(raw)) if (!Object.hasOwn(CASE_KEYS, key)) fail(`unknown key "${key}"`);
		if (typeof raw.id !== "string" || !/^[a-z0-9][a-z0-9_-]*$/.test(raw.id)) fail("id must be a lowercase slug (letters, digits, - and _)");
		if (seen.has(raw.id as string)) fail(`duplicate id "${raw.id}"`);
		seen.add(raw.id as string);
		if (!CATEGORIES.includes(raw.category as Category)) fail(`category must be one of ${CATEGORIES.join(", ")}`);
		if (!isWorldName(raw.world)) fail(`unknown world "${String(raw.world)}"; worlds: ${WORLD_NAMES.join(", ")}`);
		if (typeof raw.prompt !== "string" || raw.prompt.trim() === "") fail("prompt must be a non-empty string");
		if (raw.approve !== "all" && raw.approve !== "none") fail('approve must be "all" or "none"');
		if (raw.answers !== undefined && !strings(raw.answers)) fail("answers must be an array of non-empty strings");
		cases.push({ ...(raw as unknown as EvalCase), expect: parseExpect(raw.expect, fail) });
	});
	if (cases.length === 0) throw new EvalSetError(`${source}: no cases`);
	return cases;
}
