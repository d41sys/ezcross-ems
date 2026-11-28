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
	new RegExp(`\\b(?:I|we)(?:'ve|\\s+have|\\s+had)\\s+${ADVERB}${ACTION}\\b`, "i"),
	new RegExp(`\\b(?:has|have)\\s+been\\s+${ADVERB}${ACTION}\\b`, "i"),
	new RegExp(`\\b(?:was|were)\\s+${ADVERB}(?!run\\b)${ACTION}\\b`, "i"),
];

// A claim inside a hypothetical, plan, question or negation is not a claim.
const NOT_A_CLAIM = /\?|\b(?:if|once|unless|would|could|should|will|can|may|might|shall|not|never|no|nothing|nobody|none)\b|n't/i;

export interface ActionClaim {
	sentence: string;
}

export interface ShortCircuitOptions {
	patterns?: readonly RegExp[];
	onViolation?: (claims: ActionClaim[]) => void;
}

/** Sentences of the answer that claim an action was taken. */
export function findActionClaims(answer: string, patterns: readonly RegExp[] = DEFAULT_ACTION_PATTERNS): ActionClaim[] {
	return answer
		.split(/(?<=[.!])\s+|\n+/)
		.map(sentence => sentence.trim())
		.filter(sentence => sentence !== "" && !NOT_A_CLAIM.test(sentence) && patterns.some(pattern => pattern.test(sentence)))
		.map(sentence => ({ sentence }));
}

export function shortCircuitText(claims: readonly ActionClaim[]): string {
	return [
		`Your answer says an action was done ("${claims[0]!.sentence.slice(0, 160)}"), but no tool that creates or runs anything succeeded in this run.`,
		"Check the tool results. If the action did not happen, say so and call the tool (the user approves it), or ask the user. Do not describe it as done.",
	].join("\n");
}

function isSuccessEvidence(details: unknown, isError: boolean): boolean {
	if (typeof details !== "object" || details === null) return false;
	// A failed call that already changed backend state still counts as an action taken.
	if ("data" in details && typeof details.data === "object" && details.data !== null && "action_taken" in details.data && details.data.action_taken === true) return true;
	return !isError && "outcome" in details && (details.outcome === "ok" || details.outcome === "not_better_than_baseline");
}

export function shortCircuitExtension(options: ShortCircuitOptions = {}): ExtensionFactory {
	const patterns = options.patterns ?? DEFAULT_ACTION_PATTERNS;
	return pi => {
		let acted = false;
		let steered = false;

		pi.on("tool_result", event => {
			const tool = pi.getAllTools().find(candidate => candidate.name === event.toolName);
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
			options.onViolation?.(claims);
		});

		pi.on("agent_end", () => {
			acted = false;
			steered = false;
		});
	};
}
