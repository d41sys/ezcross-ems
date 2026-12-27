/**
 * Curated asynchronous job-lifecycle tools (`start_job`, `get_job_status`, `cancel_job`).
 *
 * Aligns with `docs/research/platform/rust-agent-core.md §3.4`: long-running
 * backend work (forecasts, simulations, experiments, comparisons, environment
 * runs, explanations) is managed via durable job handles rather than raw Celery
 * task ids. Every tool declares both a typed input `parameters` schema and a
 * typed `outputSchema`. Mutating tools (`start_job`, `cancel_job`) require user
 * approval through `approvalExtension`; polling (`get_job_status`) is read-only.
 */

import { type Static, Type } from "@sinclair/typebox";
import { defineTool, type EzcTool } from "../tool.ts";
import { JOB_KINDS, JOB_STATUSES, TERMINAL_JOB_STATUSES, type BackendClient, type JobRecord } from "./backend.ts";
import { backendFailure } from "./forecast-tools.ts";

export interface JobToolDeps {
	backend: BackendClient;
}

export const JobKindSchema = Type.Union(JOB_KINDS.map(value => Type.Literal(value)), {
	description: "Type of backend job to start",
});

export const JobStatusSchema = Type.Union(JOB_STATUSES.map(value => Type.Literal(value)), {
	description: "Current durable job lifecycle state",
});

export const StartJobInputSchema = Type.Object({
	kind: JobKindSchema,
	workspace_id: Type.Optional(
		Type.Integer({ minimum: 1, description: "Workspace id owning the job when scoping explicitly" }),
	),
	target_id: Type.Optional(
		Type.Integer({ minimum: 1, description: "Primary domain entity id (e.g. forecast task, experiment, or simulation id)" }),
	),
	name: Type.Optional(
		Type.String({ minLength: 1, maxLength: 255, description: "Optional human-readable label for the job" }),
	),
	environment_id: Type.Optional(
		Type.Integer({ minimum: 1, description: "Target energy environment id when starting an environment or simulation job" }),
	),
	strategy_id: Type.Optional(
		Type.Integer({ minimum: 1, description: "Strategy id when running a strategy evaluation or optimization job" }),
	),
	params: Type.Optional(
		Type.Record(Type.String(), Type.Unknown(), { description: "Optional additional job parameters forwarded inside the backend payload" }),
	),
});
export type StartJobToolInput = Static<typeof StartJobInputSchema>;

export const GetJobStatusInputSchema = Type.Object({
	job_id: Type.String({ minLength: 1, description: "Durable job identifier returned by start_job" }),
});
export type GetJobStatusToolInput = Static<typeof GetJobStatusInputSchema>;

export const CancelJobInputSchema = Type.Object({
	job_id: Type.String({ minLength: 1, description: "Durable job identifier to cancel" }),
	reason: Type.Optional(Type.String({ minLength: 1, maxLength: 500, description: "Optional reason for requesting cancellation" })),
});
export type CancelJobToolInput = Static<typeof CancelJobInputSchema>;

export const JobToolOutputSchema = Type.Object({
	job_id: Type.String({ minLength: 1 }),
	kind: JobKindSchema,
	status: JobStatusSchema,
	progress_pct: Type.Union([Type.Number({ minimum: 0, maximum: 100 }), Type.Null()]),
	stage: Type.Union([Type.String(), Type.Null()]),
	created_at: Type.String({ minLength: 1 }),
	updated_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	started_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	finished_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	completed_at: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	cancellable: Type.Boolean(),
	message: Type.Optional(Type.Union([Type.String(), Type.Null()])),
	poll_after_ms: Type.Optional(Type.Union([Type.Integer({ minimum: 0 }), Type.Null()])),
	result: Type.Optional(Type.Union([Type.Record(Type.String(), Type.Unknown()), Type.Null()])),
	error: Type.Optional(Type.Union([Type.String(), Type.Null()])),
});
export type JobToolOutput = Static<typeof JobToolOutputSchema>;

export const JobCancelToolOutputSchema = Type.Object({
	job_id: Type.String({ minLength: 1 }),
	status: JobStatusSchema,
	cancelled: Type.Boolean(),
	already_terminal: Type.Optional(Type.Boolean()),
	message: Type.String(),
	running_children: Type.Optional(Type.Union([Type.Integer({ minimum: 0 }), Type.Null()])),
});
export type JobCancelToolOutput = Static<typeof JobCancelToolOutputSchema>;

const JOB_UNITS: Record<string, string> = {
	progress_pct: "%",
	poll_after_ms: "ms",
};

function toJobToolOutput(record: JobRecord): JobToolOutput {
	const completedAt = record.completed_at ?? record.finished_at ?? null;
	return {
		job_id: record.job_id,
		kind: record.kind,
		status: record.status,
		progress_pct: record.progress_pct,
		stage: record.stage,
		created_at: record.created_at,
		...(record.updated_at !== undefined ? { updated_at: record.updated_at } : {}),
		...(record.started_at !== undefined ? { started_at: record.started_at } : {}),
		...(record.finished_at !== undefined ? { finished_at: record.finished_at } : {}),
		completed_at: completedAt,
		cancellable: record.cancellable ?? !TERMINAL_JOB_STATUSES.has(record.status),
		...(record.message !== undefined ? { message: record.message } : {}),
		...(record.poll_after_ms !== undefined ? { poll_after_ms: record.poll_after_ms } : {}),
		...(record.result !== undefined ? { result: record.result } : {}),
		...(record.error !== undefined ? { error: record.error } : {}),
	};
}

function statusHint(record: JobRecord): string {
	if (record.status === "completed") return "Job completed. Report only the numbers present in result.";
	if (record.status === "failed") return "Job failed. Read `error` and tell the user; do not retry unchanged.";
	if (record.status === "cancelled") return "Job was cancelled and will not produce a result.";
	if (record.status === "cancel_requested") {
		return "Cancellation was requested; the job will stop at its next checkpoint. Poll with get_job_status to confirm.";
	}
	return "Job is still active. Poll with get_job_status or cancel with cancel_job.";
}

export function jobTools(deps: JobToolDeps): EzcTool[] {
	const { backend } = deps;

	const startJob = defineTool({
		name: "start_job",
		description:
			"Start an asynchronous backend job (simulation, forecast, optimization, experiment, environment_run, or scheduled) and return its durable job_id handle. Needs user approval. Poll progress with get_job_status and cancel with cancel_job.",
		parameters: StartJobInputSchema,
		outputSchema: JobToolOutputSchema,
		level: "simulate",
		replay: "never",
		run: async (params, signal, context) => {
			try {
				const record = await backend.startJob(
					{
						kind: params.kind,
						...(params.workspace_id !== undefined ? { workspace_id: params.workspace_id } : {}),
						...(params.target_id !== undefined ? { target_id: params.target_id } : {}),
						...(params.name !== undefined ? { name: params.name } : {}),
						...(params.environment_id !== undefined ? { environment_id: params.environment_id } : {}),
						...(params.strategy_id !== undefined ? { strategy_id: params.strategy_id } : {}),
						...(params.params !== undefined ? { params: params.params } : {}),
						...(context?.toolCallId ? { idempotency_key: context.toolCallId } : {}),
					},
					signal,
				);
				return {
					outcome: "ok",
					data: toJobToolOutput(record),
					units: JOB_UNITS,
					hint: TERMINAL_JOB_STATUSES.has(record.status)
						? statusHint(record)
						: `Job ${record.job_id} started. Follow progress with get_job_status.`,
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	const getJobStatus = defineTool({
		name: "get_job_status",
		description:
			"Poll the current status, stage, progress_pct, result, or error of an asynchronous job by the job_id start_job returned. An experiment number (EXP-40) is not a job_id: read it with get_experiment. Read-only and safe to repeat.",
		parameters: GetJobStatusInputSchema,
		outputSchema: JobToolOutputSchema,
		level: "read",
		replay: "safe",
		run: async (params, signal) => {
			try {
				const record = await backend.getJobStatus(params.job_id, signal);
				return {
					outcome: "ok",
					data: toJobToolOutput(record),
					units: JOB_UNITS,
					hint: statusHint(record),
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	const cancelJob = defineTool({
		name: "cancel_job",
		description:
			"Request cancellation of an active backend job by job_id. Queued jobs are revoked immediately; running jobs stop at the next checkpoint and already-running child jobs may finish. Needs user approval.",
		parameters: CancelJobInputSchema,
		outputSchema: JobCancelToolOutputSchema,
		level: "write_task",
		replay: "never",
		run: async (params, signal) => {
			try {
				const result = await backend.cancelJob(params.job_id, params.reason, signal);
				const data: JobCancelToolOutput = {
					job_id: result.job_id,
					status: result.status,
					cancelled: result.cancelled,
					...(result.already_terminal !== undefined ? { already_terminal: result.already_terminal } : {}),
					message: result.message,
					...(result.running_children !== undefined ? { running_children: result.running_children } : {}),
				};
				return {
					outcome: "ok",
					data,
					hint: result.cancelled
						? "Job is cancelled."
						: "Cancellation requested; poll get_job_status if you need to confirm terminal state.",
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});

	return [startJob, getJobStatus, cancelJob];
}
