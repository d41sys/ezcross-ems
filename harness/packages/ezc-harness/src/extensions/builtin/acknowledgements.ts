/**
 * Acknowledgements extension (architecture §7.1a): only the user can acknowledge a
 * pre-flight `confirm` issue. The model asks with `ask_user {confirm_issue_ids}`; the
 * user's `Accept` is stored per task, and `run_forecast` / `forecast_pipeline` get
 * their `acknowledged` list from that store, never from the model's arguments.
 *
 * EMS-specific (no omp counterpart): rides omp's `tool_call` input replacement.
 * Register it before `approvalExtension()` so the approval shows the acknowledged
 * ids that will really be used. State is rebuilt from the session log on resume:
 * `acknowledgement` entries for what was accepted (or reset), and the transcript's
 * last blocked pre-flight for the issues a question may name. An acceptance judged
 * the task as it was: a successful `update_forecast_task` clears that task's accepted
 * ids, so the next pre-flight asks again.
 */

import { askUserTool } from "../../ems/ask-user.ts";
import type { AskUserDetails } from "../../ems/ask-user.ts";
import type { ConfirmIssue, ExtensionContext, ExtensionFactory } from "../types.ts";
import type { SessionEntry } from "../../session/session-log.ts";

/** customType of the audit entry written when the user accepts issues. */
export const ACKNOWLEDGEMENT_ENTRY = "acknowledgement";
/** customType of the entry written when a run tool call carried `acknowledged` ids the user never accepted. */
export const ACK_IGNORED_ENTRY = "ack_from_args_ignored";

/** The tools whose `acknowledged` argument this extension owns. */
const ACKNOWLEDGING_TOOLS: Readonly<Record<string, true>> = { run_forecast: true, forecast_pipeline: true };

/** The tools that change a task the user may have accepted issues for. */
const TASK_CHANGING_TOOLS: Readonly<Record<string, true>> = { update_forecast_task: true };

export interface AcknowledgementData {
	taskId: number;
	issueIds: string[];
	question: string;
	acceptedBy?: string;
}

/** The `acknowledgement` entry written when a task change cleared its accepted ids. */
export interface AcknowledgementResetData {
	taskId: number;
	reset: true;
	toolName: string;
}

export interface AckIgnoredData {
	toolCallId: string;
	toolName: string;
	taskId: number;
	/** Ids the model passed that the user had not accepted. */
	dropped: string[];
}

function isString(value: unknown): value is string {
	return typeof value === "string";
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `confirm` issues a blocked run tool reports as open; undefined when the result is not a blocked pre-flight. */
function openConfirmIssues(details: unknown): ConfirmIssue[] | undefined {
	if (!isRecord(details) || details.outcome !== "blocked" || !isRecord(details.data) || !Array.isArray(details.data.issues)) return undefined;
	return details.data.issues.flatMap(issue =>
		isRecord(issue) && issue.severity === "confirm" && isString(issue.id) && isString(issue.message) ? [{ id: issue.id, message: issue.message }] : [],
	);
}

export function acknowledgementsExtension(): ExtensionFactory {
	return pi => {
		/** Accepted confirm issue ids per task id. */
		const accepted = new Map<number, Set<string>>();
		/** Confirm issues the last blocked pre-flight left open, with the task they belong to. */
		let open: { taskId: number; issues: ConfirmIssue[] } | undefined;
		let ctx: ExtensionContext | undefined;

		const observeRun = (toolName: string, input: Record<string, unknown>, details: unknown) => {
			if (ACKNOWLEDGING_TOOLS[toolName] !== true || typeof input.task_id !== "number") return;
			const issues = openConfirmIssues(details);
			if (issues) open = { taskId: input.task_id, issues: issues.filter(issue => !accepted.get(input.task_id as number)?.has(issue.id)) };
			else if (open?.taskId === input.task_id) open = undefined;
		};

		const accept = (taskId: number, ids: readonly string[]) => {
			const stored = accepted.get(taskId) ?? new Set<string>();
			for (const id of ids) stored.add(id);
			accepted.set(taskId, stored);
			if (open?.taskId === taskId) open = { taskId, issues: open.issues.filter(issue => !stored.has(issue.id)) };
		};

		const reset = (taskId: number) => {
			accepted.delete(taskId);
			// The open issues belonged to the task as it was; the next pre-flight reports them afresh.
			if (open?.taskId === taskId) open = undefined;
		};

		// Resume: replay the log in order so `open` ends up as the transcript's last pre-flight, minus what was accepted since.
		const calls = new Map<string, Record<string, unknown>>();
		for (const entry of pi.getEntries() as readonly SessionEntry[]) {
			if (entry.type === "custom" && entry.customType === ACKNOWLEDGEMENT_ENTRY && isRecord(entry.data)) {
				const data = entry.data as Partial<AcknowledgementData & AcknowledgementResetData>;
				if (typeof data.taskId !== "number") continue;
				if (data.reset === true) reset(data.taskId);
				else if (Array.isArray(data.issueIds)) accept(data.taskId, data.issueIds.filter(isString));
			} else if (entry.type === "message") {
				const message = entry.message;
				if (message.role === "assistant") {
					for (const block of message.content) if (block.type === "toolCall") calls.set(block.id, block.arguments);
				} else if (message.role === "toolResult") {
					const input = calls.get(message.toolCallId);
					if (input) observeRun(message.toolName, input, message.details);
				}
			}
		}

		pi.registerTool(
			askUserTool({
				ask: async (request, signal) => (ctx ? ctx.requestQuestion(request, signal) : { cancelled: true }),
				openConfirmIssues: () => open?.issues ?? [],
			}),
		);

		pi.on("session_start", (_event, context) => {
			ctx = context;
		});

		pi.on("tool_call", event => {
			if (ACKNOWLEDGING_TOOLS[event.toolName] !== true || typeof event.input.task_id !== "number") return undefined;
			const taskId = event.input.task_id;
			const given = Array.isArray(event.input.acknowledged) ? event.input.acknowledged.filter(isString) : [];
			const stored = [...(accepted.get(taskId) ?? [])];
			const dropped = given.filter(id => !stored.includes(id));
			if (dropped.length > 0) {
				const data: AckIgnoredData = { toolCallId: event.toolCallId, toolName: event.toolName, taskId, dropped };
				pi.appendEntry(ACK_IGNORED_ENTRY, data);
			}
			const unchanged = given.length === stored.length && given.every(id => stored.includes(id));
			if (unchanged) return undefined;
			const { acknowledged: _discarded, ...rest } = event.input;
			return { input: stored.length > 0 ? { ...rest, acknowledged: stored } : rest };
		});

		pi.on("tool_result", event => {
			if (event.toolName === "ask_user") {
				const details = event.details as Partial<AskUserDetails> | undefined;
				if (details?.accepted !== true || !details.confirm_issue_ids || !open) return;
				const data: AcknowledgementData = {
					taskId: open.taskId,
					issueIds: details.confirm_issue_ids,
					question: details.question ?? "",
					...(details.answered_by ? { acceptedBy: details.answered_by } : {}),
				};
				accept(data.taskId, data.issueIds);
				pi.appendEntry(ACKNOWLEDGEMENT_ENTRY, data);
				return;
			}
			if (TASK_CHANGING_TOOLS[event.toolName] === true) {
				const taskId = event.input.task_id;
				const succeeded = isRecord(event.details) && event.details.outcome === "ok";
				if (succeeded && typeof taskId === "number" && accepted.has(taskId)) {
					reset(taskId);
					const data: AcknowledgementResetData = { taskId, reset: true, toolName: event.toolName };
					pi.appendEntry(ACKNOWLEDGEMENT_ENTRY, data);
				}
				return;
			}
			observeRun(event.toolName, event.input, event.details);
		});
	};
}
