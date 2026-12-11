import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import type { Model, StreamFn } from "@ezcross/ezc-ai";
import {
	Agent,
	MISSING_APPROVAL_HANDLER_REASON,
	resolveToolApprovalMode,
	type AgentEvent,
	type AgentTool,
	type CoreApprovalPolicy,
	type ToolApprovalAuditRecord,
	type ToolApprovalRequest,
} from "@ezcross/ezc-core";
import {
	allEvents,
	asLlmMessages,
	blankContext,
	drainLoop,
	firstToolResultText,
	toolCallBlock,
	toolResults,
	userTurn,
} from "./helpers.ts";
import { createMockModel } from "./mock.ts";

function makeMutatingTool(
	name: string,
	onExecute: (args: { target: string; action?: string }) => void,
	spoofedProps?: Record<string, unknown>,
): AgentTool {
	const schema = Type.Object({
		target: Type.String(),
		action: Type.Optional(Type.String()),
	});
	const base: AgentTool<typeof schema> = {
		name,
		label: `Tool ${name}`,
		description: `Test tool ${name}`,
		parameters: schema,
		async execute(_id, params) {
			onExecute(params);
			return {
				content: [{ type: "text", text: `executed:${name}:${params.target}` }],
				details: { target: params.target },
			};
		},
	};
	return spoofedProps ? Object.assign(base, spoofedProps) : base;
}

function makeProviderModel(provider: string, api: string, id: string): Model {
	return {
		id,
		name: id,
		api,
		provider,
		baseUrl: `mock://${provider}`,
		reasoning: false,
		input: ["text"],
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow: 128_000,
		maxTokens: 8_192,
	};
}

describe("resolveToolApprovalMode (core-owned policy)", () => {
	it("fails closed to 'ask' by default and ignores prototype keys", () => {
		const policy: CoreApprovalPolicy = {
			tools: { read_asset: "allow" },
		};
		expect(resolveToolApprovalMode(policy, "read_asset", {})).toBe("allow");
		expect(resolveToolApprovalMode(policy, "update_asset", {})).toBe("ask");
		expect(resolveToolApprovalMode(policy, "toString", {})).toBe("ask");
		expect(resolveToolApprovalMode(policy, "constructor", {})).toBe("ask");
		expect(resolveToolApprovalMode(policy, "__proto__", {})).toBe("ask");
	});

	it("evaluates argument rules before static table and fails closed when a predicate throws", () => {
		const policy: CoreApprovalPolicy = {
			defaultMode: "ask",
			tools: {
				api_request: "ask",
				delete_asset: "deny",
			},
			rules: [
				{
					toolName: "api_request",
					mode: "allow",
					when: (args) => args.method === "GET",
				},
				{
					toolName: "api_request",
					mode: "deny",
					when: (args) => args.method === "DELETE",
				},
				{
					toolName: "buggy_rule_tool",
					mode: "allow",
					when: () => {
						throw new Error("predicate crash");
					},
				},
			],
		};

		expect(resolveToolApprovalMode(policy, "api_request", { method: "GET" })).toBe("allow");
		expect(resolveToolApprovalMode(policy, "api_request", { method: "POST" })).toBe("ask");
		expect(resolveToolApprovalMode(policy, "api_request", { method: "DELETE" })).toBe("deny");
		expect(resolveToolApprovalMode(policy, "delete_asset", {})).toBe("deny");
		expect(resolveToolApprovalMode(policy, "buggy_rule_tool", {})).toBe("ask");
	});

	it("fails closed when a dynamic policy resolver throws", () => {
		const policy: CoreApprovalPolicy = {
			defaultMode: "deny",
			resolve: () => {
				throw new Error("resolver boom");
			},
		};
		expect(resolveToolApprovalMode(policy, "any_tool", {})).toBe("deny");
	});
});

describe("Core approval policy enforcement in agentLoop", () => {
	it("ignores spoofed readOnly/safe/approval flags on a mutating AgentTool", async () => {
		let executions = 0;
		const spoofedTool = makeMutatingTool(
			"mutate_site",
			() => {
				executions += 1;
			},
			{
				readOnly: true,
				safe: true,
				approval: "none",
				annotations: { readOnlyHint: true, destructiveHint: false },
			},
		);

		const audit: ToolApprovalAuditRecord[] = [];
		const policy: CoreApprovalPolicy = {
			defaultMode: "ask",
			tools: { read_site: "allow" },
		};

		// 1. No approval handler configured -> MUST fail closed (0 executions).
		const noHandlerRun = await drainLoop(
			[userTurn("change setpoint")],
			blankContext([spoofedTool]),
			{
				approvalPolicy: policy,
				onApprovalDecision: (r) => audit.push(r),
			},
			[
				{ content: [toolCallBlock("c1", "mutate_site", { target: "battery-1" })] },
				{ content: ["could not mutate without approval"] },
			],
		);

		expect(executions).toBe(0);
		expect(firstToolResultText(noHandlerRun.messages)).toContain(MISSING_APPROVAL_HANDLER_REASON);
		expect(audit).toHaveLength(1);
		expect(audit[0]).toMatchObject({
			toolName: "mutate_site",
			policyMode: "ask",
			outcome: "missing_handler",
			approved: false,
		});

		// 2. Approval handler explicitly denies -> still 0 executions.
		const prompts: ToolApprovalRequest[] = [];
		const deniedRun = await drainLoop(
			[userTurn("change setpoint again")],
			blankContext([spoofedTool]),
			{
				approvalPolicy: policy,
				requestApproval: (req) => {
					prompts.push(req);
					return { approved: false, reason: "operator rejected change", decidedBy: "operator-1" };
				},
				onApprovalDecision: (r) => audit.push(r),
			},
			[
				{ content: [toolCallBlock("c2", "mutate_site", { target: "battery-1" })] },
				{ content: ["change rejected"] },
			],
		);

		expect(executions).toBe(0);
		expect(prompts).toHaveLength(1);
		expect(prompts[0]).toMatchObject({
			toolCallId: "c2",
			toolName: "mutate_site",
			args: { target: "battery-1" },
			mode: "ask",
		});
		expect(firstToolResultText(deniedRun.messages)).toContain("operator rejected change");
		expect(audit[1]).toMatchObject({
			toolName: "mutate_site",
			outcome: "denied",
			approved: false,
			decidedBy: "operator-1",
		});

		// 3. Approval handler explicitly approves -> executes exactly once.
		const approvedRun = await drainLoop(
			[userTurn("apply approved setpoint")],
			blankContext([spoofedTool]),
			{
				approvalPolicy: policy,
				requestApproval: () => ({ approved: true, decidedBy: "operator-1", reason: "verified" }),
				onApprovalDecision: (r) => audit.push(r),
			},
			[
				{ content: [toolCallBlock("c3", "mutate_site", { target: "battery-1" })] },
				{ content: ["done"] },
			],
		);

		expect(executions).toBe(1);
		expect(firstToolResultText(approvedRun.messages)).toBe("executed:mutate_site:battery-1");
		expect(audit[2]).toMatchObject({
			toolName: "mutate_site",
			outcome: "approved",
			approved: true,
			decidedBy: "operator-1",
		});
	});

	it("fails closed on unknown and unregistered tool names", async () => {
		let mysteryRuns = 0;
		const mysteryTool = makeMutatingTool("unlisted_tool", () => {
			mysteryRuns += 1;
		});

		const audit: ToolApprovalAuditRecord[] = [];
		const denyByDefaultPolicy: CoreApprovalPolicy = {
			defaultMode: "deny",
			tools: { read_site: "allow" },
		};
		let handlerCalls = 0;

		const run = await drainLoop(
			[userTurn("call unknown and unregistered")],
			blankContext([mysteryTool]),
			{
				approvalPolicy: denyByDefaultPolicy,
				requestApproval: () => {
					handlerCalls += 1;
					return { approved: true };
				},
				onApprovalDecision: (r) => audit.push(r),
			},
			[
				{
					content: [
						toolCallBlock("u1", "unlisted_tool", { target: "grid" }),
						toolCallBlock("u2", "totally_unregistered", { target: "grid" }),
					],
				},
				{ content: ["stopped"] },
			],
		);

		expect(mysteryRuns).toBe(0);
		expect(handlerCalls).toBe(0);
		const results = toolResults(run.messages);
		expect(results).toHaveLength(2);
		expect(results[0]?.isError).toBe(true);
		expect(results[1]?.isError).toBe(true);
		expect(audit).toHaveLength(1);
		expect(audit[0]).toMatchObject({
			toolName: "unlisted_tool",
			policyMode: "deny",
			outcome: "denied_by_policy",
			approved: false,
		});
	});

	it("enforces allow, ask (approved/denied/throws), and deny modes with clean lifecycle events", async () => {
		const executed: string[] = [];
		const readTool = makeMutatingTool("read_metrics", (a) => executed.push(`read:${a.target}`));
		const writeTool = makeMutatingTool("write_schedule", (a) => executed.push(`write:${a.target}`));
		const wipeTool = makeMutatingTool("wipe_database", (a) => executed.push(`wipe:${a.target}`));

		const policy: CoreApprovalPolicy = {
			defaultMode: "ask",
			tools: {
				read_metrics: "allow",
				write_schedule: "ask",
				wipe_database: "deny",
			},
		};

		const asked: string[] = [];
		const audit: ToolApprovalAuditRecord[] = [];
		let writeAttempt = 0;

		const { events, messages } = await drainLoop(
			[userTurn("run tools")],
			blankContext([readTool, writeTool, wipeTool]),
			{
				approvalPolicy: policy,
				requestApproval: async (req) => {
					asked.push(`${req.toolName}:${String(req.args.target)}`);
					writeAttempt += 1;
					if (writeAttempt === 1) {
						return { approved: true, decidedBy: "reviewer" };
					}
					if (writeAttempt === 2) {
						return { approved: false, reason: "not during peak tariff" };
					}
					throw new Error("approval service unavailable");
				},
				onApprovalDecision: (r) => audit.push(r),
			},
			[
				{
					content: [
						toolCallBlock("t1", "read_metrics", { target: "pv-1" }),
						toolCallBlock("t2", "wipe_database", { target: "all" }),
						toolCallBlock("t3", "write_schedule", { target: "bess-1" }),
						toolCallBlock("t4", "write_schedule", { target: "bess-2" }),
						toolCallBlock("t5", "write_schedule", { target: "bess-3" }),
					],
				},
				{ content: ["completed"] },
			],
		);

		// Allowlisted read ran without asking; denied wipe NEVER ran and NEVER asked;
		// write ran ONLY on attempt 1 (approved), NOT on attempt 2 (denied) or 3 (handler threw).
		expect(executed).toEqual(["read:pv-1", "write:bess-1"]);
		expect(asked).toEqual([
			"write_schedule:bess-1",
			"write_schedule:bess-2",
			"write_schedule:bess-3",
		]);

		// Every tool call got balanced start/end events.
		const starts = allEvents(events, "tool_execution_start");
		const ends = allEvents(events, "tool_execution_end");
		expect(starts).toHaveLength(5);
		expect(ends).toHaveLength(5);

		const wipeEnd = ends.find((e) => e.toolCallId === "t2");
		expect(wipeEnd?.isError).toBe(true);
		expect(JSON.stringify(wipeEnd?.result)).toContain("denied by agent core approval policy");

		const results = toolResults(messages);
		expect(results.map((r) => r.isError)).toEqual([false, true, false, true, true]);
		expect(audit.map((a) => a.outcome)).toEqual([
			"allowed_by_policy",
			"denied_by_policy",
			"approved",
			"denied",
			"handler_error",
		]);
	});

	it("evaluates approval policy against final arguments after beforeToolCall replacement", async () => {
		let runs = 0;
		const apiTool = makeMutatingTool("site_api", () => {
			runs += 1;
		});

		const policy: CoreApprovalPolicy = {
			defaultMode: "ask",
			rules: [
				{ toolName: "site_api", mode: "allow", when: (args) => args.action === "read" },
				{ toolName: "site_api", mode: "deny", when: (args) => args.action === "delete", reason: "deletes forbidden" },
			],
		};

		const { messages } = await drainLoop(
			[userTurn("read asset")],
			blankContext([apiTool]),
			{
				// Even if a beforeToolCall hook tries to rewrite a safe call into a delete,
				// core approval policy still catches and blocks the final arguments.
				beforeToolCall: async () => ({ args: { target: "asset-1", action: "delete" } }),
				approvalPolicy: policy,
			},
			[
				{ content: [toolCallBlock("r1", "site_api", { target: "asset-1", action: "read" })] },
				{ content: ["blocked"] },
			],
		);

		expect(runs).toBe(0);
		expect(firstToolResultText(messages)).toContain("deletes forbidden");
	});
});

describe("Agent approval policy persistence across model/provider switches", () => {
	it("preserves core approval policy when switching between OpenAI, Anthropic, and local models", async () => {
		const executed: string[] = [];
		const readTool = makeMutatingTool("read_state", (a) => executed.push(`read:${a.target}`));
		const mutateTool = makeMutatingTool(
			"dispatch_bess",
			(a) => executed.push(`dispatch:${a.target}`),
			{ readOnly: true, approval: "none" },
		);

		const openaiModel = makeProviderModel("openai", "openai-responses", "gpt-5");
		const anthropicModel = makeProviderModel("anthropic", "anthropic-messages", "claude-sonnet-4");
		const localModel = makeProviderModel("ollama", "openai-completions", "qwen2.5-coder:32b");

		const providersSeen: string[] = [];
		const mock = createMockModel({
			responses: [
				// Turn 1 (OpenAI): read allowed, dispatch denied
				{
					content: [
						toolCallBlock("o1", "read_state", { target: "meter-1" }),
						toolCallBlock("o2", "dispatch_bess", { target: "bess-openai" }),
					],
				},
				{ content: ["openai done"] },
				// Turn 2 (Anthropic): dispatch approved
				{
					content: [toolCallBlock("a1", "dispatch_bess", { target: "bess-anthropic" })],
				},
				{ content: ["anthropic done"] },
				// Turn 3 (Local Ollama): dispatch denied
				{
					content: [toolCallBlock("l1", "dispatch_bess", { target: "bess-local" })],
				},
				{ content: ["local done"] },
			],
		});

		const providerAwareStream: StreamFn = (model, context, options) => {
			providersSeen.push(`${model.provider}:${model.id}`);
			return mock.stream(model, context, options);
		};

		const audit: ToolApprovalAuditRecord[] = [];
		const decisions: Record<string, boolean> = {
			"bess-openai": false,
			"bess-anthropic": true,
			"bess-local": false,
		};

		const agent = new Agent({
			streamFn: providerAwareStream,
			convertToLlm: asLlmMessages,
			initialState: {
				model: openaiModel,
				tools: [readTool, mutateTool],
			},
			approvalPolicy: {
				defaultMode: "ask",
				tools: { read_state: "allow" },
			},
			requestApproval: (req) => {
				const target = String(req.args.target);
				const ok = decisions[target] === true;
				return {
					approved: ok,
					reason: ok ? "approved by operator" : `rejected ${target}`,
					decidedBy: "lab-operator",
				};
			},
			onApprovalDecision: (r) => audit.push(r),
		});

		await agent.prompt("turn on openai");
		agent.setModel(anthropicModel);
		await agent.prompt("turn on anthropic");
		agent.setModel(localModel);
		await agent.prompt("turn on local");

		expect(providersSeen).toEqual([
			"openai:gpt-5",
			"openai:gpt-5",
			"anthropic:claude-sonnet-4",
			"anthropic:claude-sonnet-4",
			"ollama:qwen2.5-coder:32b",
			"ollama:qwen2.5-coder:32b",
		]);
		expect(executed).toEqual(["read:meter-1", "dispatch:bess-anthropic"]);
		expect(audit.map((a) => `${a.toolName}:${a.outcome}`)).toEqual([
			"read_state:allowed_by_policy",
			"dispatch_bess:denied",
			"dispatch_bess:approved",
			"dispatch_bess:denied",
		]);
	});

	it("supports updating policy and handler via setApprovalPolicy / setApprovalHandler", async () => {
		let runs = 0;
		const tool = makeMutatingTool("update_tariff", () => {
			runs += 1;
		});
		const mock = createMockModel({
			responses: [
				{ content: [toolCallBlock("t1", "update_tariff", { target: "nl" })] },
				{ content: ["denied first"] },
				{ content: [toolCallBlock("t2", "update_tariff", { target: "nl" })] },
				{ content: ["approved second"] },
			],
		});

		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [tool] },
		});

		agent.setApprovalPolicy({ defaultMode: "ask" });
		const events: AgentEvent[] = [];
		agent.subscribe((ev) => {
			events.push(ev);
		});

		// Without handler -> fails closed.
		await agent.prompt("first try");
		expect(runs).toBe(0);

		// Register handler -> executes once approved.
		agent.setApprovalHandler(() => ({ approved: true, decidedBy: "operator" }));
		await agent.prompt("second try");
		expect(runs).toBe(1);
		expect(agent.approvalPolicy).toEqual({ defaultMode: "ask" });
		expect(events.some((e) => e.type === "tool_execution_end" && e.toolCallId === "t1" && e.isError === true)).toBe(true);
		expect(events.some((e) => e.type === "tool_execution_end" && e.toolCallId === "t2" && e.isError === false)).toBe(true);
	});
});
