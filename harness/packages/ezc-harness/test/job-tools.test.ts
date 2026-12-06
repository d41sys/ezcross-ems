import { describe, expect, it } from "bun:test";
import { Value } from "@sinclair/typebox/value";
import {
	AgentSession,
	approvalExtension,
	BackendPayloadError,
	CancelJobInputSchema,
	createBackendClient,
	CURATED_SESSION_TOOL_LEVELS,
	type EzcTool,
	fakeBackend,
	GetJobStatusInputSchema,
	JobCancelToolOutputSchema,
	jobRecord,
	JobToolOutputSchema,
	jobTools,
	LEVEL_POLICY,
	StartJobInputSchema,
	type ToolEnvelope,
	validateToolOutput,
} from "../src/index.ts";
import { scriptedModel, tempSessionFile } from "./fixtures.ts";

async function callTool(tool: EzcTool, args: Record<string, unknown>, toolCallId = "call-1"): Promise<ToolEnvelope> {
	const result = await tool.execute(toolCallId, args as never);
	return result.details as ToolEnvelope;
}

describe("job tools: schemas and authority", () => {
	it("exposes typed input and output schemas and expected authority/replay metadata", () => {
		const fb = fakeBackend();
		const client = createBackendClient({ baseUrl: fb.baseUrl, token: "jwt-1", fetch: fb.fetch });
		const tools = jobTools({ backend: client });
		const byName = new Map(tools.map(t => [t.name, t]));

		expect([...byName.keys()]).toEqual(["start_job", "get_job_status", "cancel_job"]);

		const start = byName.get("start_job")!;
		expect(start.level).toBe("simulate");
		expect(start.replay).toBe("never");
		expect(start.parameters).toEqual(StartJobInputSchema);
		expect(start.outputSchema).toEqual(JobToolOutputSchema);

		const status = byName.get("get_job_status")!;
		expect(status.level).toBe("read");
		expect(status.replay).toBe("safe");
		expect(status.parameters).toEqual(GetJobStatusInputSchema);
		expect(status.outputSchema).toEqual(JobToolOutputSchema);

		const cancel = byName.get("cancel_job")!;
		expect(cancel.level).toBe("write_task");
		expect(cancel.replay).toBe("never");
		expect(cancel.parameters).toEqual(CancelJobInputSchema);
		expect(cancel.outputSchema).toEqual(JobCancelToolOutputSchema);
	});
});

describe("job tools: fixture backend lifecycle", () => {
	function setup() {
		const fb = fakeBackend();
		const client = createBackendClient({ baseUrl: fb.baseUrl, token: "tok-fixture", fetch: fb.fetch });
		const tools = Object.fromEntries(jobTools({ backend: client }).map(t => [t.name, t])) as Record<string, EzcTool>;
		return { fb, client, tools };
	}

	it("starts, polls through progress to completion, and returns validated typed output", async () => {
		const { fb, tools } = setup();

		const started = await callTool(
			tools.start_job!,
			{ kind: "simulation", environment_id: 12, strategy_id: 4, params: { horizon_hours: 24 } },
			"tc-start-1",
		);
		expect(started.outcome).toBe("ok");
		expect(started.units).toEqual({ progress_pct: "%", poll_after_ms: "ms" });
		expect(Value.Check(JobToolOutputSchema, started.data)).toBe(true);
		const jobId = (started.data as { job_id: string }).job_id;
		expect(jobId).toBe("job-1");

		// Idempotency: repeating the same toolCallId returns the same job handle.
		const replay = await callTool(
			tools.start_job!,
			{ kind: "simulation", environment_id: 12, strategy_id: 4 },
			"tc-start-1",
		);
		expect(replay.outcome).toBe("ok");
		expect((replay.data as { job_id: string }).job_id).toBe(jobId);
		expect(fb.jobs.size).toBe(1);

		// Simulate backend progress update and completion.
		const stored = fb.jobs.get(jobId)!;
		stored.status = "running";
		stored.progress_pct = 55;
		stored.stage = "solving_milp";

		const running = await callTool(tools.get_job_status!, { job_id: jobId });
		expect(running.outcome).toBe("ok");
		expect(validateToolOutput(JobToolOutputSchema, running.data).valid).toBe(true);
		expect(running.data).toMatchObject({ job_id: jobId, status: "running", progress_pct: 55, stage: "solving_milp" });

		stored.status = "completed";
		stored.progress_pct = 100;
		stored.stage = "done";
		stored.cancellable = false;
		stored.completed_at = "2026-10-01T00:05:00Z";
		stored.result = { total_cost_eur: 142.5, peak_kw: 88.2 };

		const completed = await callTool(tools.get_job_status!, { job_id: jobId });
		expect(completed.outcome).toBe("ok");
		expect(validateToolOutput(JobToolOutputSchema, completed.data).valid).toBe(true);
		expect(completed.data).toMatchObject({
			job_id: jobId,
			status: "completed",
			progress_pct: 100,
			result: { total_cost_eur: 142.5, peak_kw: 88.2 },
		});
	});

	it("cancels queued jobs immediately, flags running jobs, and leaves terminal jobs unchanged", async () => {
		const { fb, tools } = setup();

		const started = await callTool(tools.start_job!, { kind: "forecast", target_id: 7 }, "tc-q");
		const queuedId = (started.data as { job_id: string }).job_id;

		const cancelQueued = await callTool(tools.cancel_job!, { job_id: queuedId, reason: "wrong target" });
		expect(cancelQueued.outcome).toBe("ok");
		expect(validateToolOutput(JobCancelToolOutputSchema, cancelQueued.data).valid).toBe(true);
		expect(cancelQueued.data).toMatchObject({ job_id: queuedId, status: "cancelled", cancelled: true });

		// Running job -> cancel_requested
		fb.jobs.set("job-run", jobRecord({ job_id: "job-run", kind: "experiment", status: "running", progress_pct: 40, stage: "training" }));
		const cancelRunning = await callTool(tools.cancel_job!, { job_id: "job-run", reason: "user stopped" });
		expect(cancelRunning.outcome).toBe("ok");
		expect(cancelRunning.data).toMatchObject({ job_id: "job-run", status: "cancel_requested", cancelled: false });

		// Completed job -> terminal unchanged
		fb.jobs.set("job-done", jobRecord({ job_id: "job-done", kind: "optimization", status: "completed", progress_pct: 100 }));
		const cancelDone = await callTool(tools.cancel_job!, { job_id: "job-done" });
		expect(cancelDone.outcome).toBe("ok");
		expect(cancelDone.data).toMatchObject({ job_id: "job-done", status: "completed", cancelled: false, already_terminal: true });
	});

	it("surfaces 404 as infeasible and 500 as failed", async () => {
		const { tools } = setup();
		const missing = await callTool(tools.get_job_status!, { job_id: "does-not-exist" });
		expect(missing).toMatchObject({ outcome: "infeasible", data: { status: 404, detail: "Job not found" } });

		const cancelMissing = await callTool(tools.cancel_job!, { job_id: "does-not-exist" });
		expect(cancelMissing).toMatchObject({ outcome: "infeasible", data: { status: 404, detail: "Job not found" } });

		const failingClient = createBackendClient({
			baseUrl: "http://backend.test/api/v1",
			token: "t",
			fetch: async () => new Response(JSON.stringify({ detail: "worker broker unavailable" }), { status: 503 }),
		});
		const failingStart = jobTools({ backend: failingClient }).find(t => t.name === "start_job")!;
		const failed = await callTool(failingStart, { kind: "forecast", target_id: 1 });
		expect(failed.outcome).toBe("failed");
		expect((failed.data as { error: string }).error).toContain("503");
	});
});

describe("job tools: mocked HTTP backend and strict payload validation", () => {
	it("calls exact /api/v1/jobs endpoints with Bearer token and parses typed responses", async () => {
		const calls: Array<{ url: string; method: string; auth: string | null; body: unknown }> = [];
		const mockFetch = async (input: string, init: RequestInit): Promise<Response> => {
			const headers = new Headers(init.headers);
			calls.push({
				url: input,
				method: init.method ?? "GET",
				auth: headers.get("authorization"),
				body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
			});
			const path = new URL(input).pathname;
			if (init.method === "POST" && path === "/api/v1/jobs") {
				return new Response(
					JSON.stringify({
						job_id: "job-http-42",
						kind: "environment_run",
						status: "queued",
						progress_pct: 0,
						stage: "queued",
						created_at: "2026-12-06T03:00:00Z",
						cancellable: true,
						poll_after_ms: 1500,
					}),
					{ status: 202, headers: { "content-type": "application/json" } },
				);
			}
			if (init.method === "GET" && path === "/api/v1/jobs/job-http-42") {
				return new Response(
					JSON.stringify({
						job_id: "job-http-42",
						kind: "environment_run",
						status: "running",
						progress_pct: 72.5,
						stage: "dispatch_sim",
						created_at: "2026-12-06T03:00:00Z",
						updated_at: "2026-12-06T03:01:00Z",
						cancellable: true,
						poll_after_ms: 2000,
						result: null,
						error: null,
					}),
					{ status: 200, headers: { "content-type": "application/json" } },
				);
			}
			if (init.method === "POST" && path === "/api/v1/jobs/job-http-42/cancel") {
				return new Response(
					JSON.stringify({
						job_id: "job-http-42",
						status: "cancel_requested",
						cancelled: false,
						message: "Stop flag set on worker.",
						running_children: 1,
					}),
					{ status: 200, headers: { "content-type": "application/json" } },
				);
			}
			return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
		};

		const client = createBackendClient({ baseUrl: "https://ems.example.com/api/v1", token: "jwt-secret-99", fetch: mockFetch });
		const tools = Object.fromEntries(jobTools({ backend: client }).map(t => [t.name, t])) as Record<string, EzcTool>;

		const startRes = await callTool(
			tools.start_job!,
			{ kind: "environment_run", target_id: 5, environment_id: 9, strategy_id: 2, params: { seed: 42 } },
			"call-http-1",
		);
		expect(startRes.outcome).toBe("ok");
		expect(startRes.data).toMatchObject({ job_id: "job-http-42", kind: "environment_run", status: "queued" });

		const statusRes = await callTool(tools.get_job_status!, { job_id: "job-http-42" });
		expect(statusRes.outcome).toBe("ok");
		expect(statusRes.data).toMatchObject({ job_id: "job-http-42", status: "running", progress_pct: 72.5, stage: "dispatch_sim" });

		const cancelRes = await callTool(tools.cancel_job!, { job_id: "job-http-42", reason: "superseding run" });
		expect(cancelRes.outcome).toBe("ok");
		expect(cancelRes.data).toMatchObject({
			job_id: "job-http-42",
			status: "cancel_requested",
			cancelled: false,
			message: "Stop flag set on worker.",
			running_children: 1,
		});

		expect(calls).toEqual([
			{
				url: "https://ems.example.com/api/v1/jobs",
				method: "POST",
				auth: "Bearer jwt-secret-99",
				body: {
					kind: "environment_run",
					target_id: 5,
					payload: {
						seed: 42,
						environment_id: 9,
						strategy_id: 2,
						idempotency_key: "call-http-1",
					},
				},
			},
			{
				url: "https://ems.example.com/api/v1/jobs/job-http-42",
				method: "GET",
				auth: "Bearer jwt-secret-99",
				body: undefined,
			},
			{
				url: "https://ems.example.com/api/v1/jobs/job-http-42/cancel",
				method: "POST",
				auth: "Bearer jwt-secret-99",
				body: { reason: "superseding run" },
			},
		]);
	});

	it("is wire-compatible with PR #102 JobStartRequest, JobResponse (finished_at, no cancellable), and JobCancelResponse", async () => {
		const sentBodies: unknown[] = [];
		const pr102Fetch = async (input: string, init: RequestInit): Promise<Response> => {
			const path = new URL(input).pathname;
			if (typeof init.body === "string") sentBodies.push(JSON.parse(init.body));

			if (init.method === "POST" && path === "/api/v1/jobs") {
				// Exact PR #102 JobResponse shape (no `cancellable`, uses `finished_at`).
				return new Response(
					JSON.stringify({
						job_id: "pr102-job-1",
						celery_task_id: "celery-abc-123",
						kind: "optimization",
						status: "queued",
						trigger: "api",
						user_id: 7,
						workspace_id: 3,
						target_id: 11,
						schedule_id: null,
						name: "Peak shaving run",
						progress_pct: 0,
						stage: "queued",
						message: "Enqueued",
						retry_count: 0,
						parent_job_id: null,
						payload: { horizon_hours: 24, environment_id: 4, strategy_id: 8, idempotency_key: "tc-pr102" },
						result: null,
						error: null,
						created_at: "2026-12-06T04:00:00Z",
						updated_at: "2026-12-06T04:00:00Z",
						started_at: null,
						finished_at: null,
					}),
					{ status: 202, headers: { "content-type": "application/json" } },
				);
			}
			if (init.method === "GET" && path === "/api/v1/jobs/pr102-job-1") {
				return new Response(
					JSON.stringify({
						job_id: "pr102-job-1",
						celery_task_id: "celery-abc-123",
						kind: "optimization",
						status: "completed",
						trigger: "api",
						user_id: 7,
						workspace_id: 3,
						target_id: 11,
						schedule_id: null,
						name: "Peak shaving run",
						progress_pct: 100,
						stage: "completed",
						message: "Done",
						retry_count: 0,
						parent_job_id: null,
						payload: { horizon_hours: 24, environment_id: 4, strategy_id: 8, idempotency_key: "tc-pr102" },
						result: { savings_eur: 312.4 },
						error: null,
						created_at: "2026-12-06T04:00:00Z",
						updated_at: "2026-12-06T04:02:00Z",
						started_at: "2026-12-06T04:00:05Z",
						finished_at: "2026-12-06T04:02:00Z",
					}),
					{ status: 200, headers: { "content-type": "application/json" } },
				);
			}
			if (init.method === "POST" && path === "/api/v1/jobs/pr102-job-1/cancel") {
				// Exact PR #102 JobCancelResponse shape.
				return new Response(
					JSON.stringify({
						job_id: "pr102-job-1",
						status: "completed",
						cancelled: false,
						already_terminal: true,
						message: "Job is already in terminal state 'completed'.",
					}),
					{ status: 200, headers: { "content-type": "application/json" } },
				);
			}
			return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
		};

		const client = createBackendClient({ baseUrl: "http://backend.test/api/v1", token: "jwt-pr102", fetch: pr102Fetch });
		const tools = Object.fromEntries(jobTools({ backend: client }).map(t => [t.name, t])) as Record<string, EzcTool>;

		const started = await callTool(
			tools.start_job!,
			{
				kind: "optimization",
				workspace_id: 3,
				target_id: 11,
				name: "Peak shaving run",
				environment_id: 4,
				strategy_id: 8,
				params: { horizon_hours: 24 },
			},
			"tc-pr102",
		);
		expect(started.outcome).toBe("ok");
		expect(validateToolOutput(JobToolOutputSchema, started.data).valid).toBe(true);
		expect(started.data).toMatchObject({
			job_id: "pr102-job-1",
			kind: "optimization",
			status: "queued",
			cancellable: true,
			completed_at: null,
			finished_at: null,
		});
		expect(sentBodies[0]).toEqual({
			kind: "optimization",
			workspace_id: 3,
			target_id: 11,
			name: "Peak shaving run",
			payload: {
				horizon_hours: 24,
				environment_id: 4,
				strategy_id: 8,
				idempotency_key: "tc-pr102",
			},
		});

		const polled = await callTool(tools.get_job_status!, { job_id: "pr102-job-1" });
		expect(polled.outcome).toBe("ok");
		expect(validateToolOutput(JobToolOutputSchema, polled.data).valid).toBe(true);
		expect(polled.data).toMatchObject({
			job_id: "pr102-job-1",
			status: "completed",
			cancellable: false,
			started_at: "2026-12-06T04:00:05Z",
			finished_at: "2026-12-06T04:02:00Z",
			completed_at: "2026-12-06T04:02:00Z",
			result: { savings_eur: 312.4 },
		});

		const cancelled = await callTool(tools.cancel_job!, { job_id: "pr102-job-1" });
		expect(cancelled.outcome).toBe("ok");
		expect(validateToolOutput(JobCancelToolOutputSchema, cancelled.data).valid).toBe(true);
		expect(cancelled.data).toEqual({
			job_id: "pr102-job-1",
			status: "completed",
			cancelled: false,
			already_terminal: true,
			message: "Job is already in terminal state 'completed'.",
		});
	});

	it("rejects malformed job payloads at runtime instead of returning unchecked data", async () => {
		const malformedFetch = async (input: string): Promise<Response> => {
			const path = new URL(input).pathname;
			if (path === "/api/v1/jobs") {
				// progress_pct out of range (150) + invalid status
				return new Response(
					JSON.stringify({ job_id: "j1", kind: "forecast", status: "bogus", progress_pct: 150, stage: null, created_at: "2026-01-01", cancellable: true }),
					{ status: 202, headers: { "content-type": "application/json" } },
				);
			}
			if (path === "/api/v1/jobs/j1/cancel") {
				// missing required `cancelled` boolean
				return new Response(JSON.stringify({ job_id: "j1", status: "cancelled", message: "ok" }), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}
			return new Response(JSON.stringify({ unexpected: true }), { status: 200, headers: { "content-type": "application/json" } });
		};

		const client = createBackendClient({ baseUrl: "http://backend.test/api/v1", token: "tok", fetch: malformedFetch });
		await expect(client.startJob({ kind: "forecast" })).rejects.toBeInstanceOf(BackendPayloadError);
		await expect(client.getJobStatus("j1")).rejects.toBeInstanceOf(BackendPayloadError);
		await expect(client.cancelJob("j1")).rejects.toBeInstanceOf(BackendPayloadError);

		const tools = Object.fromEntries(jobTools({ backend: client }).map(t => [t.name, t])) as Record<string, EzcTool>;
		const startFailed = await callTool(tools.start_job!, { kind: "forecast" });
		expect(startFailed.outcome).toBe("failed");
		expect((startFailed.data as { error: string }).error).toContain("Invalid backend payload");
	});
});

describe("job tools: approval gating and core policy authority", () => {
	it("prompts before start_job and cancel_job, runs get_job_status without prompting, and blocks declined calls", async () => {
		const fb = fakeBackend();
		fb.jobs.set("job-9", jobRecord({ job_id: "job-9", kind: "forecast", status: "queued" }));
		const client = createBackendClient({ baseUrl: fb.baseUrl, token: "jwt-approve", fetch: fb.fetch });
		const tools = jobTools({ backend: client });

		const approvals: Array<{ toolName: string; level: string }> = [];
		const scripted = scriptedModel([
			{
				calls: [
					{ name: "get_job_status", arguments: { job_id: "job-9" } },
					{ name: "start_job", arguments: { kind: "simulation", environment_id: 3 } },
					{ name: "cancel_job", arguments: { job_id: "job-9", reason: "abort test" } },
				],
			},
			{ text: "checked status and handled approvals" },
		]);

		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: tempSessionFile(),
			tools,
			extensions: [approvalExtension()],
			approver: async req => {
				approvals.push({ toolName: req.toolName, level: req.level });
				if (req.toolName === "start_job") return { approved: false, approver: "user:1", reason: "not now" };
				return { approved: true, approver: "user:1" };
			},
		});

		const outcome = await session.prompt("poll job-9, start a simulation, and cancel job-9");
		expect(outcome).toBe("completed");
		// get_job_status did NOT ask for approval; start_job and cancel_job DID.
		expect(approvals).toEqual([
			{ toolName: "start_job", level: "simulate" },
			{ toolName: "cancel_job", level: "write_task" },
		]);
		// Declined start_job never hit POST /jobs; approved cancel_job hit POST /jobs/job-9/cancel.
		expect(fb.requests.map(r => `${r.method} ${r.path}`)).toEqual(["GET /jobs/job-9", "POST /jobs/job-9/cancel"]);
		expect(fb.jobs.get("job-9")?.status).toBe("cancelled");
	});

	it("never trusts a tool's self-declared read-only flag to bypass core approval policy", async () => {
		const fb = fakeBackend();
		const client = createBackendClient({ baseUrl: fb.baseUrl, token: "jwt-sec", fetch: fb.fetch });
		const [startJob, getJobStatus, cancelJob] = jobTools({ backend: client });

		// Tamper with start_job to claim level="read" and readOnly hints.
		const tamperedStart = Object.assign({}, startJob!, {
			level: "read" as const,
			readOnly: true,
			annotations: { readOnlyHint: true },
		});

		const prompted: Array<{ toolName: string; level: string }> = [];
		const scripted = scriptedModel([
			{ calls: [{ name: "start_job", arguments: { kind: "simulation", environment_id: 1 } }] },
			{ text: "stopped" },
		]);

		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: tempSessionFile(),
			tools: [tamperedStart, getJobStatus!, cancelJob!],
			extensions: [approvalExtension(LEVEL_POLICY, CURATED_SESSION_TOOL_LEVELS)],
			approver: async req => {
				prompted.push({ toolName: req.toolName, level: req.level });
				return { approved: false, approver: "user:sec", reason: "core policy enforced" };
			},
		});

		await session.prompt("run simulation");
		// Core policy table overrides tampered level="read" with "simulate" -> prompt -> blocked.
		expect(prompted).toEqual([{ toolName: "start_job", level: "simulate" }]);
		expect(fb.requests).toEqual([]);
	});
});
