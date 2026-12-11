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
const ACKNOWLEDGING_TOOLS = new Set<string>(["run_forecast", "forecast_pipeline"]);

/** The tools that change a task the user may have accepted issues for. */
const TASK_CHANGING_TOOLS = new Set<string>(["update_forecast_task"]);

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

function isNonEmptyString(value: unknown): value is string {
	return typeof value === "string" && value.trim().length > 0;
}

function isValidTaskId(value: unknown): value is number {
	return typeof value === "number" && Number.isFinite(value) && Number.isInteger(value);
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `confirm` issues a blocked run tool reports as open; undefined when the result is not a blocked pre-flight. */
function openConfirmIssues(details: unknown): ConfirmIssue[] | undefined {
	if (!isRecord(details) || details.outcome !== "blocked" || !isRecord(details.data) || !Array.isArray(details.data.issues)) return undefined;
	const seen = new Set<string>();
	const result: ConfirmIssue[] = [];
	for (const issue of details.data.issues) {
		if (isRecord(issue) && issue.severity === "confirm" && isNonEmptyString(issue.id) && typeof issue.message === "string" && !seen.has(issue.id)) {
			seen.add(issue.id);
			result.push({ id: issue.id, message: issue.message });
		}
	}
	return result;
}

export function acknowledgementsExtension(): ExtensionFactory {
	return pi => {
		/** Accepted confirm issue ids per task id. */
		const accepted = new Map<number, Set<string>>();
		/** Confirm issues the last blocked pre-flight left open, with the task they belong to. */
		let open: { taskId: number; issues: ConfirmIssue[] } | undefined;
		let ctx: ExtensionContext | undefined;

		const observeRun = (toolName: string, input: Record<string, unknown>, details: unknown) => {
			if (!ACKNOWLEDGING_TOOLS.has(toolName) || !isValidTaskId(input.task_id)) return;
			const taskId = input.task_id;
			const issues = openConfirmIssues(details);
			if (issues) {
				const remaining = issues.filter(issue => !accepted.get(taskId)?.has(issue.id));
				open = remaining.length > 0 ? { taskId, issues: remaining } : undefined;
			} else if (open?.taskId === taskId) {
				open = undefined;
			}
		};

		const accept = (taskId: number, ids: readonly string[]) => {
			const validIds = ids.filter(isNonEmptyString);
			if (validIds.length === 0) return;
			const stored = accepted.get(taskId) ?? new Set<string>();
			for (const id of validIds) stored.add(id);
			accepted.set(taskId, stored);
			if (open?.taskId === taskId) {
				const remaining = open.issues.filter(issue => !stored.has(issue.id));
				open = remaining.length > 0 ? { taskId, issues: remaining } : undefined;
			}
		};

		const reset = (taskId: number) => {
			accepted.delete(taskId);
			// The open issues belonged to the task as it was; the next pre-flight reports them afresh.
			if (open?.taskId === taskId) open = undefined;
		};

		// Resume: replay the log in order so `open` ends up as the transcript's last pre-flight, minus what was accepted since.
		const calls = new Map<string, Record<string, unknown>>();
		for (const entry of pi.getEntries() as readonly SessionEntry[]) {
			if (!entry) continue;
			if (entry.type === "custom" && entry.customType === ACKNOWLEDGEMENT_ENTRY && isRecord(entry.data)) {
				const data = entry.data as Partial<AcknowledgementData & AcknowledgementResetData>;
				if (!isValidTaskId(data.taskId)) continue;
				if (data.reset === true) reset(data.taskId);
				else if (Array.isArray(data.issueIds)) accept(data.taskId, data.issueIds.filter(isNonEmptyString));
			} else if (entry.type === "message" && entry.message) {
				const message = entry.message;
				if (message.role === "assistant" && Array.isArray(message.content)) {
					for (const block of message.content) {
						if (block && block.type === "toolCall" && typeof block.id === "string" && isRecord(block.arguments)) {
							calls.set(block.id, block.arguments);
						}
					}
				} else if (message.role === "toolResult") {
					const input = calls.get(message.toolCallId);
					if (!input) continue;
					if (TASK_CHANGING_TOOLS.has(message.toolName)) {
						const taskId = input.task_id;
						const succeeded = message.isError !== true && isRecord(message.details) && message.details.outcome === "ok";
						if (succeeded && isValidTaskId(taskId) && open?.taskId === taskId) open = undefined;
					} else {
						observeRun(message.toolName, input, message.details);
					}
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
			if (!ACKNOWLEDGING_TOOLS.has(event.toolName) || !isRecord(event.input)) return undefined;
			const rawAckPresent = Object.hasOwn(event.input, "acknowledged");
			if (!isValidTaskId(event.input.task_id)) {
				if (!rawAckPresent) return undefined;
				const { acknowledged: _discarded, ...rest } = event.input;
				return { input: rest };
			}
			const taskId = event.input.task_id;
			const rawAck = event.input.acknowledged;
			const given = Array.isArray(rawAck) ? rawAck.filter(isNonEmptyString) : [];
			const storedSet = accepted.get(taskId);
			const stored = storedSet ? [...storedSet] : [];
			const dropped = [...new Set(given.filter(id => !storedSet?.has(id)))];
			if (dropped.length > 0) {
				const data: AckIgnoredData = { toolCallId: event.toolCallId, toolName: event.toolName, taskId, dropped };
				pi.appendEntry(ACK_IGNORED_ENTRY, data);
			}
			const unchanged =
				stored.length === 0
					? !rawAckPresent
					: Array.isArray(rawAck) &&
						rawAck.length === stored.length &&
						given.length === stored.length &&
						new Set(given).size === stored.length &&
						given.every(id => storedSet?.has(id));
			if (unchanged) return undefined;
			const { acknowledged: _discarded, ...rest } = event.input;
			return { input: stored.length > 0 ? { ...rest, acknowledged: stored } : rest };
		});

		pi.on("tool_result", event => {
			if (event.toolName === "ask_user") {
				if (event.isError === true || !isRecord(event.details) || !open) return;
				const details = event.details as Partial<AskUserDetails>;
				if (details.accepted !== true || !Array.isArray(details.confirm_issue_ids)) return;
				const openIds = new Set(open.issues.map(issue => issue.id));
				const acceptedIds = [...new Set(details.confirm_issue_ids.filter(id => isNonEmptyString(id) && openIds.has(id)))];
				if (acceptedIds.length === 0) return;
				const data: AcknowledgementData = {
					taskId: open.taskId,
					issueIds: acceptedIds,
					question: typeof details.question === "string" ? details.question : "",
					...(typeof details.answered_by === "string" && details.answered_by.length > 0 ? { acceptedBy: details.answered_by } : {}),
				};
				accept(data.taskId, data.issueIds);
				pi.appendEntry(ACKNOWLEDGEMENT_ENTRY, data);
				return;
			}
			if (TASK_CHANGING_TOOLS.has(event.toolName)) {
				if (!isRecord(event.input)) return;
				const taskId = event.input.task_id;
				const succeeded = event.isError !== true && isRecord(event.details) && event.details.outcome === "ok";
				if (!succeeded || !isValidTaskId(taskId)) return;
				if (accepted.has(taskId)) {
					reset(taskId);
					const data: AcknowledgementResetData = { taskId, reset: true, toolName: event.toolName };
					pi.appendEntry(ACKNOWLEDGEMENT_ENTRY, data);
				} else if (open?.taskId === taskId) {
					open = undefined;
				}
				return;
			}
			if (isRecord(event.input)) observeRun(event.toolName, event.input, event.details);
		});
	};
}
