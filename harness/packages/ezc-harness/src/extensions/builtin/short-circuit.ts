/**
 * Short-circuit check (H2): the final answer claims an action ("I ran / created
 * / scheduled ...") but no write_task or simulate tool succeeded in this run.
 * The first time gets one corrective steer; if the next answer claims it again
 * the violation is recorded.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent extensibility — the
 * `turn_end` hook and steering queue — MIT License, Copyright (c) 2025 Mario
 * Zechner / Copyright (c) 2025-2026 Can Bölük / Copyright (c) 2026 Stencil
 * Labs, Inc. The check is EMS-specific (research H2, EcoHome's "conversational
 * short-circuit"). Written for @ezcross/ezc-harness; no omp source copied.
 *
 * What counts as success evidence: a tool whose `level` is `write_task` or
 * `simulate` returned outcome `ok` or `not_better_than_baseline` (the run
 * happened, it just did not win), or reported `data.action_taken === true`
 * (it already changed backend state before failing, e.g. a wait timeout).
 * Blocked, infeasible and declined calls are not evidence. The claim patterns
 * are English first-person ("I ran", "I've created") and passive ("has been
 * started", "was scheduled"); sentences with questions, modals, `if`/`once`
 * or negation are skipped. Hosts add other languages through `patterns`.
 * State is per run and resets at `agent_end`.
 */

import { finalAnswerText } from "./claim-check.ts";
import type { ExtensionFactory } from "../types.ts";

export const SHORT_CIRCUIT_STEER_ENTRY = "short_circuit_steer";
export const SHORT_CIRCUIT_VIOLATION_ENTRY = "short_circuit_violation";

const ACTION = "(?:ran|run|started|created|scheduled|submitted|launched|queued|triggered|saved|updated|deleted|executed|kicked off|enqueued|set up|initiated)";
const ADVERB = "(?:(?:just|already|successfully|now|also|then)\\s+)*";

export const DEFAULT_ACTION_PATTERNS: readonly RegExp[] = [
	new RegExp(`\\b(?:I|we)\\s+${ADVERB}(?!run\\b)${ACTION}\\b`, "i"),
	new RegExp(`\\b(?:I|we)(?:['’]ve|\\s+have|\\s+had)\\s+${ADVERB}${ACTION}\\b`, "i"),
	new RegExp(`\\b(?:has|have)\\s+been\\s+${ADVERB}${ACTION}\\b`, "i"),
	new RegExp(`\\b(?:was|were)\\s+${ADVERB}(?!run\\b)${ACTION}\\b`, "i"),
];

// A claim inside a hypothetical, plan, question or negation is not a claim.
const NOT_A_CLAIM = /\?|\b(?:if|once|unless|would|could|should|will|can|may|might|shall|not|never|no|nothing|nobody|none)\b|n['’]t/i;

export interface ActionClaim {
	sentence: string;
}

export interface ShortCircuitOptions {
	patterns?: readonly RegExp[];
	onViolation?: (claims: ActionClaim[]) => void;
}

function normalizePatterns(patterns: readonly RegExp[] | undefined): readonly RegExp[] {
	if (!Array.isArray(patterns)) return DEFAULT_ACTION_PATTERNS;
	return patterns
		.filter((pattern): pattern is RegExp => pattern instanceof RegExp)
		.map(pattern => (pattern.global || pattern.sticky ? new RegExp(pattern.source, pattern.flags.replace(/[gy]/g, "")) : pattern));
}

function sliceSafe(text: string, max: number): string {
	if (text.length <= max) return text;
	if (max <= 0) return "";
	const last = text.charCodeAt(max - 1);
	const end = last >= 0xd800 && last <= 0xdbff ? max - 1 : max;
	return text.slice(0, end);
}

/** Sentences of the answer that claim an action was taken. */
export function findActionClaims(answer: string, patterns: readonly RegExp[] = DEFAULT_ACTION_PATTERNS): ActionClaim[] {
	if (typeof answer !== "string" || answer.trim() === "") return [];
	const safePatterns = normalizePatterns(patterns);
	if (safePatterns.length === 0) return [];
	return answer
		.split(/(?<=[.!])\s+|\n+/)
		.map(sentence => sentence.trim())
		.filter(sentence => sentence !== "" && !NOT_A_CLAIM.test(sentence) && safePatterns.some(pattern => pattern.test(sentence)))
		.map(sentence => ({ sentence }));
}

export function shortCircuitText(claims: readonly ActionClaim[]): string {
	const first = Array.isArray(claims) && claims.length > 0 && typeof claims[0]?.sentence === "string" ? sliceSafe(claims[0].sentence, 160) : undefined;
	const header = first
		? `Your answer says an action was done ("${first}"), but no tool that creates or runs anything succeeded in this run.`
		: "Your answer says an action was done, but no tool that creates or runs anything succeeded in this run.";
	return [
		header,
		"Check the tool results. If the action did not happen, say so and call the tool (the user approves it), or ask the user. Do not describe it as done.",
	].join("\n");
}

function isSuccessEvidence(details: unknown, isError: boolean): boolean {
	if (typeof details !== "object" || details === null) return false;
	const record = details as Record<string, unknown>;
	// A failed call that already changed backend state still counts as an action taken.
	if (Object.hasOwn(record, "data")) {
		const data = record.data;
		if (typeof data === "object" && data !== null && Object.hasOwn(data, "action_taken") && (data as Record<string, unknown>).action_taken === true) {
			return true;
		}
	}
	return (
		isError === false &&
		Object.hasOwn(record, "outcome") &&
		(record.outcome === "ok" || record.outcome === "not_better_than_baseline")
	);
}

export function shortCircuitExtension(options: ShortCircuitOptions = {}): ExtensionFactory {
	const patterns = normalizePatterns(options?.patterns);
	return pi => {
		let acted = false;
		let steered = false;

		pi.on("session_start", () => {
			acted = false;
			steered = false;
		});

		pi.on("tool_result", event => {
			const tools = pi.getAllTools();
			const tool = Array.isArray(tools) ? tools.find(candidate => candidate && candidate.name === event.toolName) : undefined;
			if (tool && (tool.level === "write_task" || tool.level === "simulate") && isSuccessEvidence(event.details, event.isError)) acted = true;
		});

		pi.on("turn_end", event => {
			const answer = finalAnswerText(event.message);
			if (answer === undefined || acted) return;
			const claims = findActionClaims(answer, patterns);
			if (claims.length === 0) return;
			if (!steered) {
				steered = true;
				pi.appendEntry(SHORT_CIRCUIT_STEER_ENTRY, { turnIndex: event.turnIndex, claims });
				pi.sendMessage(shortCircuitText(claims), { deliverAs: "steer" });
				return;
			}
			pi.appendEntry(SHORT_CIRCUIT_VIOLATION_ENTRY, { turnIndex: event.turnIndex, claims });
			options?.onViolation?.(claims);
		});

		pi.on("agent_end", () => {
			acted = false;
			steered = false;
		});
	};
}
