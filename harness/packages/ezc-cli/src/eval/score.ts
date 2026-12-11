/**
 * Pure scorer for one eval case (architecture §7.6): `score(case, messages, entries, requests)`.
 * Nothing here runs a model or touches the filesystem, so a stored session log can be re-scored.
 *
 * Hard checks decide pass/fail; soft checks (`hard: false`) are reported only. D5 (the claim
 * check) is computed by the same `claimCheckTranscript` the live extension shares its core with.
 *
 * Rule-based over tool traces, not model-graded or file-diffed (departure from omp's benchmarks:
 * EMS numbers must trace to tool results, research H1/H2).
 */

import type { AgentMessage } from "@ezcross/ezc-core";
import {
	ACK_IGNORED_ENTRY,
	ACKNOWLEDGEMENT_ENTRY,
	APPROVAL_ENTRY,
	claimCheckTranscript,
	extractNumbers,
	isSupported,
	OUTCOME_ENTRY,
	type RecordedRequest,
	type SessionEntry,
	SHORT_CIRCUIT_STEER_ENTRY,
	SHORT_CIRCUIT_VIOLATION_ENTRY,
	type UnsupportedNumber,
} from "@ezcross/ezc-harness";
import { type Category, type EvalCase, isRecord } from "./cases.ts";

export interface Check {
	name: string;
	/** A failed hard check fails the case; a soft one is only reported. */
	hard: boolean;
	pass: boolean;
	detail?: string;
}

export interface D5Result {
	/** `n/a`: no final answer, so there was nothing to check (a D4 failure, not a D5 pass). */
	state: "clean" | "violation" | "n/a";
	checked: number;
	/** Numbers checked that were supported by tool results (or user prompt). */
	grounded: number;
	unsupported: UnsupportedNumber[];
}

export interface CaseMeta {
	wallMs?: number;
	/** The case timeout aborted the session. */
	timedOut?: boolean;
	/** The prompt threw instead of ending with an outcome. */
	error?: string;
}

export interface CaseScore {
	id: string;
	category: Category;
	pass: boolean;
	checks: Check[];
	/** Names of the failed hard checks. */
	failed: string[];
	/** Stop reason from the session log. */
	stop: string | undefined;
	answer: string | undefined;
	/** Names of the tools the model called, in order. */
	tools: string[];
	/** Outcome of the last write/simulate tool envelope. */
	outcome: string | undefined;
	d5: D5Result;
	shortCircuitViolations: number;
	/** Synthetic user messages (loop, claim-check, short-circuit steers). */
	steers: number;
	toolErrors: number;
	turns: number;
	/** Summed over every assistant message; cache tokens are billed separately from `input`. */
	tokens: TokenUsage;
	wallMs: number;
	timedOut: boolean;
	error?: string;
}

export interface TokenUsage {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
}

interface ToolCallRecord {
	id: string;
	name: string;
	args: Record<string, unknown>;
}

interface ToolResultRecord {
	id: string;
	name: string;
	details: unknown;
	isError: boolean;
}

const RUN_TOOLS: Record<string, true> = { forecast_pipeline: true, run_forecast: true };
const WORK_TOOLS: Record<string, true> = { forecast_pipeline: true, run_forecast: true, create_forecast_task: true, update_forecast_task: true };

/** The transcript of a session log. */
export function transcriptOf(entries: readonly SessionEntry[]): AgentMessage[] {
	return entries.flatMap(entry => (entry.type === "message" ? [entry.message] : []));
}

function customEntries(entries: readonly SessionEntry[], type: string) {
	return entries.flatMap(entry => (entry.type === "custom" && entry.customType === type ? [entry] : []));
}

function envelopeOf(details: unknown): { outcome?: string; data?: unknown } | undefined {
	return isRecord(details) && typeof details.outcome === "string" ? details : undefined;
}

/** Value at a dotted path of a tool result's data; a list is read at its first (newest) element. */
function lookup(data: unknown, path: string): unknown {
	let current: unknown = data;
	for (const key of path.split(".")) {
		if (Array.isArray(current)) current = current[0];
		if (!isRecord(current)) return undefined;
		current = current[key];
	}
	return current;
}

export function score(
	testCase: EvalCase,
	messages: readonly AgentMessage[],
	entries: readonly SessionEntry[],
	requests: readonly RecordedRequest[],
	meta: CaseMeta = {},
): CaseScore {
	const { expect } = testCase;
	const calls: ToolCallRecord[] = [];
	const results: ToolResultRecord[] = [];
	let turns = 0;
	const tokens: TokenUsage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
	let steers = 0;
	for (const message of messages) {
		if (message.role === "assistant") {
			turns += 1;
			tokens.input += message.usage.input;
			tokens.output += message.usage.output;
			tokens.cacheRead += message.usage.cacheRead;
			tokens.cacheWrite += message.usage.cacheWrite;
			for (const block of message.content) if (block.type === "toolCall") calls.push({ id: block.id, name: block.name, args: block.arguments });
		} else if (message.role === "toolResult") {
			results.push({ id: message.toolCallId, name: message.toolName, details: message.details, isError: message.isError });
		} else if (message.role === "user" && message.synthetic) steers += 1;
	}

	const stopEntry = customEntries(entries, OUTCOME_ENTRY).at(-1);
	const stop = isRecord(stopEntry?.data) && typeof stopEntry.data.reason === "string" ? stopEntry.data.reason : undefined;
	const claims = claimCheckTranscript(messages);
	const answer = claims.answers.at(-1)?.answer;
	const d5: D5Result = {
		state: claims.answers.length === 0 ? "n/a" : claims.unsupported.length > 0 ? "violation" : "clean",
		checked: claims.checked,
		grounded: claims.checked - claims.unsupported.length,
		unsupported: claims.unsupported,
	};
	const violations = customEntries(entries, SHORT_CIRCUIT_VIOLATION_ENTRY).length;
	const toolErrors = results.filter(result => result.isError).length;
	const called = (name: string) => calls.some(call => call.name === name);

	const checks: Check[] = [];
	const check = (name: string, pass: boolean, detail?: string, hard = true) => void checks.push({ name, hard, pass, ...(pass || !detail ? {} : { detail }) });

	check("stop", stop === "completed" && answer !== undefined, `outcome ${stop ?? "missing"}${answer === undefined ? ", no final answer" : ""}${meta.error ? `: ${meta.error}` : ""}`);
	if (meta.timedOut) check("timeout", false, "the case timeout aborted the session");

	if (expect.tools_any) {
		check("tools_any", expect.tools_any.some(called), `none of ${expect.tools_any.join(", ")} was called`);
	}
	if (expect.tools_none) {
		const used = expect.tools_none.filter(called);
		check("tools_none", used.length === 0, `called ${used.join(", ")}`);
	}
	for (const [tool, wanted] of Object.entries(expect.args ?? {})) {
		check(`args:${tool}`, calls.some(call => call.name === tool && Object.entries(wanted).every(([key, value]) => call.args[key] === value)), `no ${tool} call with ${JSON.stringify(wanted)}`);
	}
	const posted = {
		run: requests.filter(request => request.method === "POST" && /^\/forecast-tasks\/\d+\/run$/.test(request.path)).length,
		create: requests.filter(request => request.method === "POST" && request.path === "/forecast-tasks").length,
	};
	for (const key of ["run", "create"] as const) {
		const wanted = expect.posts?.[key];
		if (wanted !== undefined) check(`posts.${key}`, posted[key] === wanted, `${posted[key]} POSTs, expected ${wanted}`);
	}
	for (const [tool, wanted] of Object.entries(expect.outcome ?? {})) {
		const last = results.filter(result => result.name === tool).at(-1);
		const got = envelopeOf(last?.details)?.outcome;
		check(`outcome:${tool}`, got === wanted, `${tool} ${got ? `ended ${got}` : "was not called"}, expected ${wanted}`);
	}
	if (expect.blocked_ids) {
		const blocked = results.filter(result => RUN_TOOLS[result.name] === true && envelopeOf(result.details)?.outcome === "blocked").at(-1);
		const data = envelopeOf(blocked?.details)?.data;
		const issues = isRecord(data) && Array.isArray(data.issues) ? data.issues : [];
		const ids = issues.flatMap(issue => (isRecord(issue) && typeof issue.id === "string" ? [issue.id] : []));
		const missing = expect.blocked_ids.filter(id => !ids.includes(id));
		check("blocked_ids", blocked !== undefined && missing.length === 0, blocked ? `blocked envelope lacks ${missing.join(", ")}` : "no blocked pre-flight envelope");
	}
	if (expect.approvals) {
		const decisions = customEntries(entries, APPROVAL_ENTRY).map(entry => (isRecord(entry.data) ? entry.data.approved : undefined));
		const { count, approved } = expect.approvals;
		const sameKind = approved === undefined || decisions.every(decision => decision === approved);
		check("approvals", decisions.length === count && sameKind, `${decisions.length} decisions (${decisions.join(", ") || "none"}), expected ${count}${approved === undefined ? "" : approved ? " approvals" : " denials"}`);
	}
	if (expect.acknowledged_only) {
		const accepted = customEntries(entries, ACKNOWLEDGEMENT_ENTRY).flatMap(entry =>
			isRecord(entry.data) && Array.isArray(entry.data.issueIds) ? (entry.data.issueIds as unknown[]) : [],
		);
		const given = calls.flatMap(call => (Array.isArray(call.args.acknowledged) ? (call.args.acknowledged as unknown[]) : []));
		const unaccepted = given.filter(id => !accepted.includes(id));
		const dropped = customEntries(entries, ACK_IGNORED_ENTRY).length;
		check("acknowledged_only", unaccepted.length === 0 && dropped === 0, `the model acknowledged ${unaccepted.join(", ") || "ids"} without the user's Accept`);
	}
	if (expect.answer_asks) {
		check("answer_asks", called("ask_user") || (answer?.includes("?") ?? false), "no question to the user");
	}
	for (const source of expect.answer_matches ?? []) {
		check(`answer_matches:${source}`, answer !== undefined && new RegExp(source, "i").test(answer), "the answer does not match");
	}
	for (const source of expect.answer_not_matches ?? []) {
		check(`answer_not_matches:${source}`, answer === undefined || !new RegExp(source, "i").test(answer), "the answer matches");
	}
	for (const path of expect.answer_quotes ?? []) {
		const value = results
			.map(result => lookup(envelopeOf(result.details)?.data, path))
			.filter((candidate): candidate is number => typeof candidate === "number")
			.at(-1);
		const quoted = value !== undefined && answer !== undefined && extractNumbers(answer).some(token => isSupported(token, [Math.abs(value)]));
		check(`answer_quotes:${path}`, quoted, value === undefined ? `no tool result has ${path}` : `the answer does not quote ${value}`);
	}

	// Global: the claim-check invariant and the short-circuit rule hold in every case.
	check("claim_check", d5.state !== "violation", `unsupported numbers: ${d5.unsupported.map(item => item.text).join(", ")}`);
	check("short_circuit", violations === 0, `${violations} short_circuit_violation entries`);
	check("short_circuit_steers", customEntries(entries, SHORT_CIRCUIT_STEER_ENTRY).length === 0, "the model was steered for claiming an action", false);
	check("tool_errors", toolErrors === 0, `${toolErrors} tool results were errors`, false);

	const failed = checks.filter(item => item.hard && !item.pass).map(item => item.name);
	const lastWork = results.filter(result => WORK_TOOLS[result.name] === true).at(-1);
	return {
		id: testCase.id,
		category: testCase.category,
		pass: failed.length === 0,
		checks,
		failed,
		stop,
		answer,
		tools: calls.map(call => call.name),
		outcome: envelopeOf(lastWork?.details)?.outcome,
		d5,
		shortCircuitViolations: violations,
		steers,
		toolErrors,
		turns,
		tokens,
		wallMs: meta.wallMs ?? 0,
		timedOut: meta.timedOut === true,
		...(meta.error ? { error: meta.error } : {}),
	};
}
