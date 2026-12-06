/**
 * `ask_user`: the model puts one question to the user and waits (architecture §7.1a).
 *
 * Tool contract adapted from omp's `ask` tool (packages/coding-agent/src/tools/ask.ts);
 * rewritten for @ezcross/ezc-harness. Departures from omp: one question per call; a
 * question that asks the user to accept pre-flight `confirm` issues shows two fixed
 * options (`Accept` / `Don't accept`) and ignores the model's own; cancelling (Stop,
 * a headless session) resolves the call with `details.cancelled` instead of throwing;
 * no timeout and no auto-selected option, because an EMS question has no safe default.
 */

import type { AgentToolResult } from "@ezcross/ezc-core";
import { type Static, Type } from "@sinclair/typebox";
import type { ConfirmIssue, QuestionAnswer, QuestionOption, QuestionRequest } from "../extensions/types.ts";
import type { EzcTool } from "../tool.ts";

/** The two choices a confirm question always offers; only `Accept` acknowledges the issues. */
export const ACCEPT_OPTION = "Accept";
export const DECLINE_OPTION = "Don't accept";

/** System-prompt text every host appends: who may acknowledge confirm issues. */
export const ASK_USER_GUIDANCE =
	"Never decide for the user. When run_forecast or forecast_pipeline is blocked by 'confirm' issues, call ask_user with their ids in confirm_issue_ids and wait for the answer: only the user's Accept lifts them, so never fill `acknowledged` yourself. Ask one question at a time and never answer your own question.";

const Parameters = Type.Object({
	question: Type.String({ minLength: 1, description: "One question for the user, in plain words" }),
	options: Type.Optional(
		Type.Array(
			Type.Object({
				label: Type.String({ minLength: 1, description: "Short choice text; it is the answer you get back" }),
				description: Type.Optional(Type.String({ description: "One line on what choosing it means" })),
			}),
			{ description: "Choices to offer. The user can always type a free-text answer instead. Ignored when confirm_issue_ids is set." },
		),
	),
	recommended: Type.Optional(Type.Integer({ minimum: 0, description: "Zero-based index of the option you recommend" })),
	confirm_issue_ids: Type.Optional(
		Type.Array(Type.String({ minLength: 1 }), {
			minItems: 1,
			description:
				"Ids of open pre-flight 'confirm' issues (from a blocked run_forecast / forecast_pipeline). The user sees the issue texts with Accept / Don't accept; only Accept acknowledges them.",
		}),
	),
});

export interface AskUserDetails {
	question: string;
	options: QuestionOption[];
	/** The chosen option's label; null when the user typed an answer or nobody answered. */
	selected: string | null;
	custom?: string;
	confirm_issue_ids?: string[];
	/** Confirm questions only: true exactly when the user chose `Accept`. */
	accepted?: boolean;
	answered_by?: string;
	cancelled?: true;
	/** Set when the call itself was invalid or the answer did not match; nothing was asked or accepted. */
	error?: string;
}

export interface AskUserDeps {
	/** Puts the question to the user (the session's asker). */
	ask(request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer>;
	/** The `confirm` issues still open in the last pre-flight, with their texts. */
	openConfirmIssues(): readonly ConfirmIssue[];
}

function failure(text: string, details: Partial<AskUserDetails> & { question: string }): AgentToolResult<AskUserDetails> {
	return {
		content: [{ type: "text", text: `Error: ${text}` }],
		details: { options: [], selected: null, ...details, error: text },
		isError: true,
	};
}

const AskUserOutputSchema = Type.Object({
	question: Type.String(),
	options: Type.Array(
		Type.Object({
			label: Type.String(),
			description: Type.Optional(Type.String()),
		}),
	),
	selected: Type.Union([Type.String(), Type.Null()]),
	custom: Type.Optional(Type.String()),
	confirm_issue_ids: Type.Optional(Type.Array(Type.String())),
	accepted: Type.Optional(Type.Boolean()),
	answered_by: Type.Optional(Type.String()),
	cancelled: Type.Optional(Type.Literal(true)),
	error: Type.Optional(Type.String()),
});

export function askUserTool(deps: AskUserDeps): EzcTool {
	return {
		name: "ask_user",
		label: "ask_user",
		description:
			"Ask the user ONE question and wait for the answer. Use it for a decision or a missing fact the tools cannot give you, and to get the user's agreement to pre-flight 'confirm' issues: pass their ids in confirm_issue_ids and the user is shown the issue texts with Accept / Don't accept (your options are ignored). Only the user's Accept acknowledges confirm issues; an `acknowledged` list you pass to run_forecast or forecast_pipeline is discarded. The user can always type free text instead of choosing. Never guess an answer: if the user cancelled, say so and do not proceed as if they had agreed.",
		parameters: Parameters,
		outputSchema: AskUserOutputSchema,
		level: "read",
		replay: "never",
		async execute(toolCallId, rawParams, signal): Promise<AgentToolResult<AskUserDetails>> {
			const params = rawParams as Static<typeof Parameters>;
			const question = params.question.trim();
			if (question.length === 0) return failure("the question is empty", { question: params.question });

			const confirmIds = params.confirm_issue_ids ? [...new Set(params.confirm_issue_ids)] : undefined;
			let options: QuestionOption[];
			let recommended: number | undefined;
			let confirmIssues: ConfirmIssue[] | undefined;
			if (confirmIds) {
				const open = deps.openConfirmIssues();
				const byId = new Map(open.map(issue => [issue.id, issue]));
				const unknown = confirmIds.filter(id => !byId.has(id));
				if (unknown.length > 0) {
					const known = open.length > 0 ? `Open confirm issues: ${open.map(issue => issue.id).join(", ")}.` : "No confirm issue is open; run run_forecast or forecast_pipeline first.";
					return failure(`not open confirm issues: ${unknown.join(", ")}. ${known}`, { question, confirm_issue_ids: confirmIds });
				}
				options = [{ label: ACCEPT_OPTION }, { label: DECLINE_OPTION }];
				confirmIssues = confirmIds.map(id => byId.get(id)!);
			} else {
				options = (params.options ?? []).map(option => ({
					label: option.label.trim(),
					...(option.description ? { description: option.description } : {}),
				}));
				const labels = options.map(option => option.label);
				if (labels.some(label => label.length === 0)) return failure("an option has an empty label", { question });
				if (new Set(labels).size !== labels.length) return failure("option labels must be unique", { question });
				if (params.recommended !== undefined && params.recommended < options.length) recommended = params.recommended;
			}

			const answer = await deps.ask(
				{
					toolCallId,
					question,
					options,
					...(recommended !== undefined ? { recommended } : {}),
					...(confirmIssues ? { confirmIssues } : {}),
				},
				signal,
			);

			const base = { question, options, ...(confirmIds ? { confirm_issue_ids: confirmIds } : {}) };
			const by = answer.answeredBy ? { answered_by: answer.answeredBy } : {};
			const custom = answer.custom?.trim();
			if (!answer.cancelled && answer.selected !== undefined) {
				if (!options.some(option => option.label === answer.selected)) {
					return failure("the answer did not match any offered option; nothing was accepted", base);
				}
				return {
					content: [{ type: "text", text: answer.selected }],
					details: { ...base, selected: answer.selected, ...(confirmIds ? { accepted: answer.selected === ACCEPT_OPTION } : {}), ...by },
				};
			}
			if (!answer.cancelled && custom) {
				return {
					content: [{ type: "text", text: custom }],
					details: { ...base, selected: null, custom, ...(confirmIds ? { accepted: false } : {}), ...by },
				};
			}
			return {
				content: [{ type: "text", text: "The user did not answer (cancelled). Do not assume an answer." }],
				details: { ...base, selected: null, ...(confirmIds ? { accepted: false } : {}), cancelled: true },
			};
		},
	};
}
