/**
 * Agent class conformance tests rewritten against @ezcross/ezc-core.
 * Scenarios adapted from oh-my-pi (omp) packages/agent tests — MIT License.
 */

import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import {
	Agent,
	AgentBusyError,
	type AgentEvent,
	type AgentTool,
	type AssistantMessage,
} from "@ezcross/ezc-core";
import { userTurn, assistantTurn, asLlmMessages } from "./helpers.ts";
import { createMockModel } from "./mock.ts";

describe("Agent", () => {
	it("converts initial prompt and tools into transcript state", async () => {
		const toolSchema = Type.Object({ value: Type.String() });
		const tool: AgentTool<typeof toolSchema> = {
			name: "echo",
			label: "Echo",
			description: "Echo",
			parameters: toolSchema,
			async execute(_id, params) {
				return { content: [{ type: "text", text: params.value }] };
			},
		};
		const mock = createMockModel({
			responses: [
				{ content: [{ type: "toolCall", id: "t1", name: "echo", arguments: { value: "hi" } }] },
				{ content: ["done"] },
			],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [tool] },
		});
		await agent.prompt("run");
		expect(agent.state.messages.some((m) => m.role === "user")).toBe(true);
		expect(agent.state.messages.some((m) => m.role === "toolResult")).toBe(true);
		expect(agent.state.messages.some((m) => m.role === "assistant")).toBe(true);
	});

	it("should subscribe to events", async () => {
		const mock = createMockModel({ responses: [{ content: ["ok"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		const types: string[] = [];
		agent.subscribe((e) => {
			types.push(e.type);
		});
		await agent.prompt("hi");
		expect(types).toContain("agent_start");
		expect(types).toContain("agent_end");
	});

	it("should await async subscribers before prompt resolves", async () => {
		const mock = createMockModel({ responses: [{ content: ["ok"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		let settled = false;
		const { promise: gate, resolve: openGate } = Promise.withResolvers<void>();
		agent.subscribe(async (e) => {
			if (e.type === "agent_end") {
				await gate;
				settled = true;
			}
		});
		const p = agent.prompt("hi");
		openGate();
		await p;
		expect(settled).toBe(true);
	});

	it("waitForIdle should wait for async subscribers", async () => {
		const mock = createMockModel({ responses: [{ content: ["ok"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		let settled = false;
		const { promise: gate, resolve: openGate } = Promise.withResolvers<void>();
		agent.subscribe(async (e) => {
			if (e.type === "agent_end") {
				await gate;
				settled = true;
			}
		});
		const p = agent.prompt("hi");
		// waitForIdle includes subscriber settlement after agent_end
		queueMicrotask(() => openGate());
		await agent.waitForIdle();
		await p;
		expect(settled).toBe(true);
	});

	it("should pass the active abort signal to subscribers", async () => {
		const mock = createMockModel({ responses: [{ content: ["ok"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		let sawSignal = false;
		agent.subscribe((_e, signal) => {
			if (signal && !signal.aborted) sawSignal = true;
		});
		await agent.prompt("hi");
		expect(sawSignal).toBe(true);
	});

	it("should ignore tool updates after the tool execution settles", async () => {
		const toolSchema = Type.Object({ value: Type.String() });
		let lateUpdate: (() => void) | undefined;
		const tool: AgentTool<typeof toolSchema> = {
			name: "echo",
			label: "Echo",
			description: "Echo",
			parameters: toolSchema,
			async execute(_id, params, _signal, onUpdate) {
				onUpdate?.({ content: [{ type: "text" as const, text: "partial" }] });
				const result = { content: [{ type: "text" as const, text: params.value }] };
				queueMicrotask(() => {
					lateUpdate = () => onUpdate?.({ content: [{ type: "text" as const, text: "late" }] });
				});
				return result;
			},
		};
		const mock = createMockModel({
			responses: [
				{ content: [{ type: "toolCall", id: "t1", name: "echo", arguments: { value: "x" } }] },
				{ content: ["done"] },
			],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [tool] },
		});
		const updates: unknown[] = [];
		agent.subscribe((e) => {
			if (e.type === "tool_execution_update") updates.push(e.partialResult);
		});
		await agent.prompt("go");
		lateUpdate?.();
		await Promise.resolve();
		expect(agent.state.pendingToolCalls.size).toBe(0);
	});

	it("should support steering message queue", async () => {
		const mock = createMockModel({
			responses: [
				{ content: [{ type: "toolCall", id: "t1", name: "echo", arguments: { value: "1" } }] },
				{ content: ["after steer"] },
			],
		});
		const toolSchema = Type.Object({ value: Type.String() });
		const tool: AgentTool<typeof toolSchema> = {
			name: "echo",
			label: "Echo",
			description: "Echo",
			parameters: toolSchema,
			async execute(_id, params) {
				return { content: [{ type: "text", text: params.value }] };
			},
		};
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [tool] },
		});
		const p = agent.prompt("start");
		agent.steer(userTurn("steer now"));
		await p;
		expect(agent.state.messages.some((m) => m.role === "user" && JSON.stringify(m).includes("steer"))).toBe(true);
	});

	it("should support follow-up message queue", async () => {
		const mock = createMockModel({
			responses: [{ content: ["first"] }, { content: ["follow"] }],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		agent.followUp(userTurn("follow-up please"));
		await agent.prompt("hi");
		expect(mock.calls.length).toBeGreaterThanOrEqual(2);
		expect(agent.state.messages.some((m) => JSON.stringify(m).includes("follow-up"))).toBe(true);
	});

	it("should handle abort controller", async () => {
		const mock = createMockModel({ responses: [{ hang: true }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		const p = agent.prompt("hi");
		queueMicrotask(() => agent.abort("user cancel"));
		await p;
		const last = agent.state.messages.at(-1) as AssistantMessage;
		expect(last.role).toBe("assistant");
		expect(last.stopReason).toBe("aborted");
	});

	it("should reject reset while processing without corrupting the transcript", async () => {
		const { promise: release, resolve: go } = Promise.withResolvers<void>();
		const mock = createMockModel({
			responses: [
				async () => {
					await release;
					return { content: ["slow"] };
				},
			],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		const p = agent.prompt("hi");
		// yield so the run marks isStreaming
		await Promise.resolve();
		expect(() => agent.reset()).toThrow(/already processing/i);
		go();
		await p;
		const before = agent.state.messages.length;
		agent.reset();
		expect(agent.state.messages.length).toBe(0);
		expect(before).toBeGreaterThan(0);
	});

	it("should throw when prompt() called while streaming", async () => {
		const { promise: release, resolve: go } = Promise.withResolvers<void>();
		const mock = createMockModel({
			responses: [
				async () => {
					await release;
					return { content: ["x"] };
				},
			],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		const p = agent.prompt("one");
		await Promise.resolve();
		await expect(agent.prompt("two")).rejects.toBeInstanceOf(AgentBusyError);
		go();
		await p;
	});

	it("should throw when continue() called while streaming", async () => {
		const { promise: release, resolve: go } = Promise.withResolvers<void>();
		const mock = createMockModel({
			responses: [
				async () => {
					await release;
					return { content: ["x"] };
				},
			],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		const p = agent.prompt("one");
		await Promise.resolve();
		await expect(agent.continue()).rejects.toBeInstanceOf(AgentBusyError);
		go();
		await p;
	});

	it("continue() should process queued follow-up messages after an assistant turn", async () => {
		const mock = createMockModel({
			responses: [{ content: ["done"] }, { content: ["from follow-up"] }],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		await agent.prompt("hi");
		agent.followUp(userTurn("more"));
		await agent.continue();
		expect(mock.calls.length).toBe(2);
		expect(agent.state.messages.some((m) => JSON.stringify(m).includes("from follow-up"))).toBe(true);
	});

	it("continue() re-executes a trailing assistant's unpaired tool calls before the next model call", async () => {
		const toolSchema = Type.Object({ value: Type.String() });
		const executed: string[] = [];
		const tool: AgentTool<typeof toolSchema> = {
			name: "echo",
			label: "Echo",
			description: "Echo",
			parameters: toolSchema,
			async execute(_id, params) {
				executed.push(params.value);
				return { content: [{ type: "text", text: params.value }] };
			},
		};
		const mock = createMockModel({ responses: [{ content: ["after tools"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: {
				model: mock.model,
				tools: [tool],
				messages: [
					userTurn("prior"),
					assistantTurn(
						[{ type: "toolCall", id: "t1", name: "echo", arguments: { value: "replay" } }],
						"toolUse",
					),
				],
			},
		});
		await agent.continue();
		expect(executed).toEqual(["replay"]);
		expect(agent.state.messages.some((m) => m.role === "toolResult")).toBe(true);
		expect(mock.calls.length).toBe(1);
	});

	it("prompt() emits assistant error lifecycle for provider stream failures", async () => {
		const mock = createMockModel({
			responses: [{ throw: new Error("provider down") }],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		const events: AgentEvent[] = [];
		agent.subscribe((e) => {
			events.push(e);
		});
		await agent.prompt("hi");
		expect(events.some((e) => e.type === "message_end")).toBe(true);
		expect(events.some((e) => e.type === "agent_end")).toBe(true);
		const last = agent.state.messages.at(-1) as AssistantMessage;
		expect(last.stopReason).toBe("error");
		expect(last.errorMessage).toContain("provider down");
	});

	it("prompt() refreshes tools and system prompt between same-turn model calls", async () => {
		const toolSchema = Type.Object({ value: Type.String() });
		const toolA: AgentTool<typeof toolSchema> = {
			name: "a",
			label: "A",
			description: "A",
			parameters: toolSchema,
			async execute() {
				return { content: [{ type: "text", text: "a" }] };
			},
		};
		const toolB: AgentTool<typeof toolSchema> = {
			name: "b",
			label: "B",
			description: "B",
			parameters: toolSchema,
			async execute() {
				return { content: [{ type: "text", text: "b" }] };
			},
		};
		const seen: string[][] = [];
		const mock = createMockModel({
			responses: [
				{ content: [{ type: "toolCall", id: "t1", name: "a", arguments: { value: "1" } }] },
				(ctx) => {
					seen.push((ctx.tools ?? []).map((t) => t.name));
					return { content: ["done"] };
				},
			],
		});
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [toolA], systemPrompt: ["v1"] },
			afterToolCall: async () => {
				agent.setTools([toolB]);
				agent.setSystemPrompt("v2");
				return undefined;
			},
		});
		await agent.prompt("go");
		expect(seen[0]).toEqual(["b"]);
	});

});
