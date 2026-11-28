import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import { Type } from "@sinclair/typebox";
import {
	AgentSession,
	APPROVAL_ENTRY,
	type AgentSessionEvent,
	type ApprovalRequest,
	approvalExtension,
	type Approver,
	createBackendAuditSink,
	createBackendClient,
	defineTool,
	type ExtensionFactory,
	forecastTools,
	loopGuardExtension,
	OUTCOME_ENTRY,
	type SessionEntry,
	toolResultEvictionExtension,
	untrustedTextExtension,
	fakeBackend,
} from "../src/index.ts";
import { type ScriptStep, scriptedModel, tempSessionFile } from "./fixtures.ts";

const CREATE_ARGS = {
	name: "Bengtsfors day-ahead",
	forecast_type: "electric_demand",
	dataset_id: 3,
	target_column: "load_kw",
	timestamp_column: "timestamp",
	model_id: "tft",
	horizon_hours: 48,
};

function readEntries(file: string): SessionEntry[] {
	return readFileSync(file, "utf8")
		.trim()
		.split("\n")
		.slice(1)
		.map(line => JSON.parse(line) as SessionEntry);
}

function customEntries(file: string, customType: string) {
	return readEntries(file).filter(e => e.type === "custom" && e.customType === customType);
}

function extensions(): ExtensionFactory[] {
	return [approvalExtension(), loopGuardExtension(), toolResultEvictionExtension(), untrustedTextExtension()];
}

async function forecastSession(steps: ScriptStep[], approver: Approver) {
	const backend = fakeBackend();
	const scripted = scriptedModel(steps);
	const sessionFile = tempSessionFile();
	const tools = forecastTools({ backend: createBackendClient({ baseUrl: backend.baseUrl, token: "jwt-1", fetch: backend.fetch }) });
	const session = await AgentSession.create({
		model: scripted.model,
		streamFn: scripted.streamFn,
		sessionFile,
		sessionId: "s-1",
		systemPrompt: "You are the EMS forecasting assistant.",
		tools,
		extensions: extensions(),
		approver,
	});
	const events: AgentSessionEvent[] = [];
	session.subscribe(event => void events.push(event));
	return { backend, scripted, session, sessionFile, events, tools };
}

describe("AgentSession end to end (scripted model, fake backend)", () => {
	it("asks approval for create_forecast_task, runs it once approved, logs it, and resumes the transcript", async () => {
		const asked: ApprovalRequest[] = [];
		const approver: Approver = async request => {
			asked.push(request);
			return { approved: true, approver: "user:42" };
		};
		const run = await forecastSession(
			[{ calls: [{ name: "create_forecast_task", arguments: CREATE_ARGS }] }, { text: "Created task 100." }],
			approver,
		);

		const outcome = await run.session.prompt("Set up a 48 h load forecast for Bengtsfors.");
		expect(outcome).toBe("completed");

		expect(asked).toEqual([
			{ toolCallId: "call-1", toolName: "create_forecast_task", level: "write_task", input: CREATE_ARGS },
		]);
		const kinds = run.events.map(e => e.type);
		expect(kinds.indexOf("tool_approval_requested")).toBeLessThan(kinds.indexOf("tool_approval_resolved"));
		expect(kinds.indexOf("tool_approval_resolved")).toBeLessThan(kinds.indexOf("tool_execution_end"));
		expect(kinds.at(-1)).toBe("session_outcome");

		// Tool ran against the backend with the token and flat params folded into advanced_config.
		const post = run.backend.requests.find(r => r.method === "POST");
		expect(post?.path).toBe("/forecast-tasks");
		expect(post?.authorization).toBe("Bearer jwt-1");
		expect(post?.body).toMatchObject({ name: CREATE_ARGS.name, model_id: "tft", advanced_config: { horizon_hours: 48 } });
		expect(run.backend.tasks).toHaveLength(1);

		const result = run.session.messages.find(m => m.role === "toolResult");
		expect(result?.role === "toolResult" && result.isError).toBe(false);
		const text = result?.role === "toolResult" && result.content[0]?.type === "text" ? result.content[0].text : "";
		expect(text).toContain('<tool_data tool="create_forecast_task">');
		expect(text).toContain('"outcome":"ok"');

		// JSONL: model id, every message, the approval with its approver, the outcome.
		const entries = readEntries(run.sessionFile);
		expect(entries[0]).toMatchObject({ type: "model_change", modelId: "scripted-1", provider: "test" });
		expect(entries.filter(e => e.type === "message").map(e => (e.type === "message" ? e.message.role : ""))).toEqual([
			"user",
			"assistant",
			"toolResult",
			"assistant",
		]);
		expect(customEntries(run.sessionFile, APPROVAL_ENTRY)).toEqual([
			expect.objectContaining({ data: expect.objectContaining({ toolName: "create_forecast_task", approved: true, approver: "user:42" }) }),
		]);
		expect(customEntries(run.sessionFile, OUTCOME_ENTRY)).toEqual([
			expect.objectContaining({ data: { reason: "completed", modelId: "scripted-1" } }),
		]);
		for (let i = 1; i < entries.length; i++) expect(entries[i]!.parentId).toBe(entries[i - 1]!.id);

		// Resume: same id, same transcript, new turns appended to the same file.
		const next = scriptedModel([{ text: "Task 100 is ready." }]);
		const resumed = await AgentSession.resume(run.sessionFile, {
			model: next.model,
			streamFn: next.streamFn,
			tools: run.tools,
			extensions: extensions(),
			approver,
		});
		expect(resumed.sessionId).toBe("s-1");
		expect(resumed.messages).toEqual(run.session.messages);
		await resumed.prompt("Is it ready?");
		expect(next.seen[0]!.messages.map(m => m.role)).toEqual(["user", "assistant", "toolResult", "assistant", "user"]);
		expect(customEntries(run.sessionFile, OUTCOME_ENTRY)).toHaveLength(2);
	});

	it("declined approval blocks the tool, records the approver, and never reaches the backend", async () => {
		const run = await forecastSession(
			[{ calls: [{ name: "create_forecast_task", arguments: CREATE_ARGS }] }, { text: "Understood, not created." }],
			async () => ({ approved: false, approver: "user:42", reason: "wrong dataset" }),
		);
		expect(await run.session.prompt("Create it.")).toBe("completed");

		expect(run.backend.requests).toHaveLength(0);
		const result = run.session.messages.find(m => m.role === "toolResult");
		expect(result?.role === "toolResult" && result.isError).toBe(true);
		expect(JSON.stringify(result)).toContain("The user declined create_forecast_task: wrong dataset");
		expect(customEntries(run.sessionFile, APPROVAL_ENTRY)).toEqual([
			expect.objectContaining({ data: expect.objectContaining({ approved: false, approver: "user:42", reason: "wrong dataset" }) }),
		]);
		const resolved = run.events.find(e => e.type === "tool_approval_resolved");
		expect(resolved).toMatchObject({ approved: false, approver: "user:42" });
	});

	it("without an approver, prompt-level tools are declined (fail closed)", async () => {
		const backend = fakeBackend();
		const scripted = scriptedModel([{ calls: [{ name: "create_forecast_task", arguments: CREATE_ARGS }] }, { text: "ok" }]);
		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: tempSessionFile(),
			tools: forecastTools({ backend: createBackendClient({ baseUrl: backend.baseUrl, token: "t", fetch: backend.fetch }) }),
			extensions: [approvalExtension()],
		});
		await session.prompt("go");
		expect(backend.requests).toHaveLength(0);
		expect(customEntries(session.sessionFile, APPROVAL_ENTRY)[0]).toMatchObject({ data: { approved: false, approver: "none" } });
	});

	it("dispatch-level tools are denied without asking the approver", async () => {
		let executed = 0;
		let asked = 0;
		const actuate = defineTool({
			name: "set_battery_setpoint",
			description: "Send a setpoint to a battery.",
			parameters: Type.Object({ kw: Type.Number() }),
			level: "dispatch",
			replay: "never",
			run: async () => {
				executed += 1;
				return { outcome: "ok", data: null };
			},
		});
		const scripted = scriptedModel([{ calls: [{ name: "set_battery_setpoint", arguments: { kw: 50 } }] }, { text: "Not allowed." }]);
		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: tempSessionFile(),
			tools: [actuate],
			extensions: [approvalExtension()],
			approver: async () => {
				asked += 1;
				return { approved: true, approver: "user" };
			},
		});
		await session.prompt("Charge the battery at 50 kW.");
		expect(executed).toBe(0);
		expect(asked).toBe(0);
		expect(JSON.stringify(session.messages)).toContain("set_battery_setpoint (dispatch) is not permitted in this session");
	});

	it("loop guard steers after 3 identical calls and stops the run on the next repeat", async () => {
		const same = { calls: [{ name: "list_datasets", arguments: {} }] };
		const run = await forecastSession([same, same, same, same, same, same], async () => ({ approved: true, approver: "u" }));

		expect(await run.session.prompt("Which datasets?")).toBe("loop");
		// 4 model calls: three repeats, the steer, one more repeat, then the gate stops before a 5th.
		expect(run.scripted.seen).toHaveLength(4);
		const steer = run.scripted.seen[3]!.messages.at(-1);
		expect(steer?.role).toBe("user");
		expect(JSON.stringify(steer)).toContain("list_datasets 3 times in a row");
		expect(customEntries(run.sessionFile, "tool_call_loop_redirect")).toHaveLength(1);
		expect(customEntries(run.sessionFile, "tool_call_loop_stop")).toHaveLength(1);
		expect(customEntries(run.sessionFile, OUTCOME_ENTRY)[0]).toMatchObject({ data: { reason: "loop" } });

		// Eviction: superseded list_datasets results were blanked before the 4th request, newest kept.
		const results = run.scripted.seen[3]!.messages.filter(m => m.role === "toolResult");
		expect(results).toHaveLength(3);
		expect(JSON.stringify(results[0])).toContain("[evicted]");
		expect(JSON.stringify(results[1])).toContain("[evicted]");
		expect(JSON.stringify(results[2])).toContain("Bengtsfors substation");
		// The log keeps the full results.
		expect(readFileSync(run.sessionFile, "utf8")).not.toContain("[evicted]");
	});
});

describe("AgentSession audit copy", () => {
	// Debounce far beyond the test: anything on the backend arrived through a forced flush.
	async function auditedSession(steps: ScriptStep[], backend: ReturnType<typeof fakeBackend>) {
		const scripted = scriptedModel(steps);
		const client = createBackendClient({ baseUrl: backend.baseUrl, token: "jwt-1", fetch: backend.fetch });
		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: tempSessionFile(),
			sessionId: "s-audit",
			tools: forecastTools({ backend: client }),
			extensions: extensions(),
			approver: async () => ({ approved: true, approver: "user:42" }),
			auditSink: createBackendAuditSink({ client, debounceMs: 60_000, backoffMinMs: 60_000, requestTimeoutMs: 500 }),
		});
		const events: AgentSessionEvent[] = [];
		session.subscribe(event => void events.push(event));
		return { session, events };
	}

	it("has the approval on the backend before the approved tool runs, and the outcome before prompt() returns", async () => {
		const backend = fakeBackend();
		const { session } = await auditedSession(
			[{ calls: [{ name: "create_forecast_task", arguments: CREATE_ARGS }] }, { text: "Created task 100." }],
			backend,
		);
		await session.prompt("Set up a forecast.");

		const order = backend.requests.map(r => `${r.method} ${r.path}`);
		const toolRun = order.indexOf("POST /forecast-tasks");
		const approvalPost = backend.requests.findIndex(
			r => r.path === "/agent/sessions/s-audit/entries" && JSON.stringify(r.body).includes(`"customType":"${APPROVAL_ENTRY}"`),
		);
		expect(toolRun).toBeGreaterThan(-1);
		expect(approvalPost).toBeGreaterThan(-1);
		expect(approvalPost).toBeLessThan(toolRun);

		const stored = backend.audit.get("s-audit")!;
		const approval = stored.find(e => JSON.stringify(e.entry).includes(`"customType":"${APPROVAL_ENTRY}"`));
		expect(JSON.stringify(approval?.entry)).toContain('"approver":"user:42"');
		expect(stored.some(e => JSON.stringify(e.entry).includes(`"customType":"${OUTCOME_ENTRY}"`))).toBe(true);
		await session.close();
	});

	it("keeps running with the backend down, reports degraded once, and never waits on a dead backend past the cap", async () => {
		const backend = fakeBackend();
		const down = async () => new Response(JSON.stringify({ detail: "down" }), { status: 503 });
		const scripted = scriptedModel([{ calls: [{ name: "create_forecast_task", arguments: CREATE_ARGS }] }, { text: "Created." }]);
		const toolBackend = createBackendClient({ baseUrl: backend.baseUrl, token: "jwt-1", fetch: backend.fetch });
		const auditClient = createBackendClient({ baseUrl: backend.baseUrl, token: "jwt-1", fetch: down });
		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile: tempSessionFile(),
			tools: forecastTools({ backend: toolBackend }),
			extensions: extensions(),
			approver: async () => ({ approved: true, approver: "user:42" }),
			auditSink: createBackendAuditSink({ client: auditClient, debounceMs: 60_000, backoffMinMs: 60_000 }),
		});
		const states: string[] = [];
		session.subscribe(event => {
			if (event.type === "audit_status") states.push(event.state);
		});

		expect(await session.prompt("Set up a forecast.")).toBe("completed");
		expect(backend.tasks).toHaveLength(1);
		expect(states).toEqual(["degraded"]);
		await session.close();
	});
});
