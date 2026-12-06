/**
 * Claim-check (H1): every number in the final answer must appear in a tool
 * result of this run, or in a message the user wrote.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent extensibility — the
 * `turn_end` hook and steering queue — MIT License, Copyright (c) 2025 Mario
 * Zechner / Copyright (c) 2025-2026 Can Bölük / Copyright (c) 2026 Stencil
 * Labs, Inc. The check itself is EMS-specific (research H1, GridMind: "every
 * numeric in the narrative maps to a field in a stored tool output").
 * Written for @ezcross/ezc-harness; no omp source copied.
 *
 * Scope: "this run" is one `prompt()`; state resets at `agent_end`. Tool
 * numbers are taken at execution time (`tool_result`), so later eviction does
 * not matter; a follow-up prompt must re-read a tool to quote its numbers.
 * Matching rules are in `claim-numbers.ts`. `claimCheckTranscript` replays the same check over a
 * stored transcript (`ezc eval` D5), sharing `checkClaims` and the value collectors so the two cannot drift.
 *
 * `warn` (default) records a `claim_check_unsupported` log entry and calls
 * `onUnsupported`; the conversation is untouched. `block` also steers the model
 * to re-answer with tool numbers, at most `maxAttempts` times per run, then
 * records `claim_check_unresolved`. A streamed answer cannot be retracted;
 * `block` forces a corrected one after it.
 */

import type { AssistantMessage } from "@ezcross/ezc-ai";
import type { AgentMessage } from "@ezcross/ezc-core";
import { collectValues, extractNumbers, isSupported, isTrivial } from "./claim-numbers.ts";
import type { ExtensionFactory } from "../types.ts";

export type ClaimCheckMode = "warn" | "block";

export const CLAIM_UNSUPPORTED_ENTRY = "claim_check_unsupported";
export const CLAIM_UNRESOLVED_ENTRY = "claim_check_unresolved";

export interface UnsupportedNumber {
	/** As written in the answer. */
	text: string;
	/** First reading of it, sign and separators normalised. */
	value: number;
}

export interface ClaimCheckReport {
	turnIndex: number;
	mode: ClaimCheckMode;
	/** Numbers in the answer that were checked (trivial integers excluded). */
	checked: number;
	unsupported: UnsupportedNumber[];
}

export interface ClaimCheckOptions {
	mode?: ClaimCheckMode;
	/** `block` mode: corrective steers per run before giving up. Default 2. */
	maxAttempts?: number;
	/** Plain integers up to this are not checked (list numbers, counts in prose). Default 10; 0 checks them all. */
	ignoreSmallIntegers?: number;
	onUnsupported?: (report: ClaimCheckReport) => void;
}

function normalizeIgnoreSmallIntegers(value: number | undefined): number {
	if (value === undefined) return 10;
	if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return 0;
	return Math.floor(value);
}

function normalizeMaxAttempts(value: number | undefined): number {
	if (value === undefined) return 2;
	if (typeof value !== "number" || !Number.isFinite(value)) return 2;
	return Math.max(0, Math.floor(value));
}

/** Text of an assistant message that ends the turn without tool calls; undefined for intermediate turns. */
export function finalAnswerText(message: AssistantMessage): string | undefined {
	if (!message || !Array.isArray(message.content)) return undefined;
	if (message.stopReason === "aborted" || message.stopReason === "error") return undefined;
	if (message.content.some(block => block && block.type === "toolCall")) return undefined;
	const text = message.content.map(block => (block && block.type === "text" && typeof block.text === "string" ? block.text : "")).join("\n");
	return text.trim() === "" ? undefined : text;
}

/** Numbers in `answer` that none of the `known` values supports; `checked` counts the non-trivial ones. */
export function checkClaims(answer: string, known: readonly number[], ignoreUpTo: number): { checked: number; unsupported: UnsupportedNumber[] } {
	if (typeof answer !== "string" || answer.length === 0) return { checked: 0, unsupported: [] };
	const safeIgnoreUpTo = normalizeIgnoreSmallIntegers(ignoreUpTo);
	const safeKnown = Array.isArray(known) ? known : [];
	const tokens = extractNumbers(answer).filter(token => !isTrivial(token, safeIgnoreUpTo));
	const unsupported = tokens
		.filter(token => !isSupported(token, safeKnown))
		.map((token): UnsupportedNumber => ({ text: token.text, value: token.candidates[0]?.value ?? Number.NaN }));
	return { checked: tokens.length, unsupported };
}

/** Numbers a tool result puts on the record: the typed envelope, else the text the model saw. */
function toolResultValues(details: unknown, content: ReadonlyArray<{ type: string; text?: string }> | undefined, into: number[]): void {
	if (details !== undefined && details !== null) collectValues(details, into);
	else if (Array.isArray(content)) {
		for (const block of content) {
			if (block && block.type === "text" && typeof block.text === "string") collectValues(block.text, into);
		}
	}
}

/** Numbers a person wrote; steers the harness injects are synthetic and give no license. */
function userMessageValues(message: AgentMessage, into: number[]): void {
	if (!message || message.role !== "user" || message.synthetic) return;
	if (typeof message.content === "string") {
		collectValues(message.content, into);
		return;
	}
	if (!Array.isArray(message.content)) return;
	const text = message.content.map(b => (b && b.type === "text" && typeof b.text === "string" ? b.text : "")).join("\n");
	collectValues(text, into);
}

export interface TranscriptClaimReport {
	/** Index of the final-answer message in the transcript. */
	messageIndex: number;
	answer: string;
	checked: number;
	unsupported: UnsupportedNumber[];
}

export interface TranscriptClaimCheck {
	/** One entry per final answer, in order (more than one when `block` mode forced a re-answer). */
	answers: TranscriptClaimReport[];
	/** Sum over `answers`. */
	checked: number;
	unsupported: UnsupportedNumber[];
}

/**
 * Replay of the live claim-check over a stored transcript: the same extraction, the same
 * support rules, the same sources. Every final answer (an assistant message that ends a turn
 * with text, `finalAnswerText`) is checked against the tool results seen before it in its
 * prompt and the non-synthetic user messages seen so far. A non-synthetic user message
 * starts a new prompt, which drops the earlier tool numbers as the live check does at
 * `agent_end` (the one difference: a follow-up queued inside a running prompt is not a new
 * scope live). Nothing to check yields `answers: []`, which callers report as n/a, not as clean.
 */
export function claimCheckTranscript(messages: readonly AgentMessage[], options: { ignoreSmallIntegers?: number } = {}): TranscriptClaimCheck {
	const ignoreUpTo = normalizeIgnoreSmallIntegers(options?.ignoreSmallIntegers);
	const safeMessages = Array.isArray(messages) ? messages : [];
	let toolValues: number[] = [];
	const userValues: number[] = [];
	const answers: TranscriptClaimReport[] = [];
	safeMessages.forEach((message, messageIndex) => {
		if (!message) return;
		if (message.role === "user") {
			if (!message.synthetic) toolValues = [];
			userMessageValues(message, userValues);
		} else if (message.role === "toolResult") {
			toolResultValues(message.details, message.content, toolValues);
		} else if (message.role === "assistant") {
			const answer = finalAnswerText(message);
			if (answer === undefined) return;
			answers.push({ messageIndex, answer, ...checkClaims(answer, [...toolValues, ...userValues], ignoreUpTo) });
		}
	});
	return {
		answers,
		checked: answers.reduce((sum, report) => sum + report.checked, 0),
		unsupported: answers.flatMap(report => report.unsupported),
	};
}

export function claimCorrectionText(unsupported: readonly UnsupportedNumber[]): string {
	return [
		`Your answer contains numbers that no tool result of this run contains and the user did not give: ${unsupported.map(u => u.text).join(", ")}.`,
		"Answer again. Quote only numbers from tool results (rounding to the shown precision is fine), call a tool to get the number you need, or say you do not have it. Do not compute new numbers yourself.",
	].join("\n");
}

export function claimCheckExtension(options: ClaimCheckOptions = {}): ExtensionFactory {
	const mode: ClaimCheckMode = options?.mode === "block" ? "block" : "warn";
	const maxAttempts = normalizeMaxAttempts(options?.maxAttempts);
	const ignoreUpTo = normalizeIgnoreSmallIntegers(options?.ignoreSmallIntegers);
	return pi => {
		let toolValues: number[] = [];
		let userValues: number[] = [];
		let attempts = 0;

		pi.on("tool_result", event => {
			toolResultValues(event.details, event.content, toolValues);
		});

		pi.on("context", event => {
			const values: number[] = [];
			if (Array.isArray(event?.messages)) {
				for (const message of event.messages) userMessageValues(message, values);
			}
			userValues = values;
		});

		pi.on("turn_end", event => {
			const answer = finalAnswerText(event.message);
			if (answer === undefined) return;
			const { checked, unsupported } = checkClaims(answer, [...toolValues, ...userValues], ignoreUpTo);
			if (unsupported.length === 0) return;
			const report: ClaimCheckReport = { turnIndex: event.turnIndex, mode, checked, unsupported };
			pi.appendEntry(CLAIM_UNSUPPORTED_ENTRY, report);
			options?.onUnsupported?.(report);
			if (mode !== "block") return;
			if (attempts >= maxAttempts) {
				pi.appendEntry(CLAIM_UNRESOLVED_ENTRY, { ...report, attempts });
				return;
			}
			attempts += 1;
			pi.sendMessage(claimCorrectionText(unsupported), { deliverAs: "steer" });
		});

		pi.on("agent_end", () => {
			toolValues = [];
			attempts = 0;
		});
	};
}
