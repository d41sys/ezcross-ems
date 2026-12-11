import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import {
	AssistantMessageEventStreamImpl,
	emptyUsage,
	type AssistantMessage,
	type StreamFn,
} from "@ezcross/ezc-ai";
import {
	Agent,
	type AgentEvent,
	type AgentTool,
	type ToolApprovalAuditRecord,
} from "@ezcross/ezc-core";
import { asLlmMessages, toolCallBlock, toolResults } from "./helpers.ts";
import { createMockModel } from "./mock.ts";

describe("Mid-task abort and cancellation hardening", () => {
	it("aborts cleanly mid-LLM-stream and recovers for a subsequent prompt", async () => {
		const { promise: startedStreaming, resolve: markStreaming } = Promise.withResolvers<void>();
		let callCount = 0;

		const streamFn: StreamFn = (model) => {
			callCount += 1;
			const eventStream = new AssistantMessageEventStreamImpl();

			if (callCount === 1) {
				// Emit start + partial text chunk, then stall indefinitely waiting for abort.
				const partial: AssistantMessage = {
					role: "assistant",
					content: [{ type: "text", text: "partial answer " }],
					api: model.api,
					provider: model.provider,
					model: model.id,
					usage: emptyUsage(),
					stopReason: "stop",
					timestamp: Date.now(),
				};
				queueMicrotask(() => {
					eventStream.push({ type: "start", partial: { ...partial, content: [] } });
					eventStream.push({
						type: "text_delta",
						contentIndex: 0,
						delta: "partial answer ",
						partial,
					});
				});
				return eventStream;
			}

			// Second prompt runs cleanly after abort recovery.
			const finalMsg: AssistantMessage = {
				role: "assistant",
				content: [{ type: "text", text: "recovered cleanly" }],
				api: model.api,
				provider: model.provider,
				model: model.id,
				usage: emptyUsage(),
				stopReason: "stop",
				timestamp: Date.now(),
			};
			queueMicrotask(() => {
				eventStream.push({ type: "start", partial: { ...finalMsg, content: [] } });
				eventStream.push({ type: "done", reason: "stop", message: finalMsg });
			});
			return eventStream;
		};

		const agent = new Agent({
			streamFn,
			convertToLlm: asLlmMessages,
		});
		agent.subscribe((ev) => {
			if (ev.type === "message_update") {
				markStreaming();
			}
		});

		const firstPrompt = agent.prompt("long streaming response");
		await startedStreaming;
		expect(agent.state.isStreaming).toBe(true);

		agent.abort("stopped mid-stream");
		await firstPrompt;
		await agent.waitForIdle();

		expect(agent.state.isStreaming).toBe(false);
		expect(agent.state.pendingToolCalls.size).toBe(0);
		const abortedAssistant = agent.state.messages.at(-1) as AssistantMessage;
		expect(abortedAssistant.role).toBe("assistant");
		expect(abortedAssistant.stopReason).toBe("aborted");
		expect(abortedAssistant.errorMessage).toBe("stopped mid-stream");
		expect(abortedAssistant.content).toEqual([{ type: "text", text: "partial answer " }]);

		// Subsequent prompt runs cleanly on the same Agent.
		await agent.prompt("next prompt");
		expect(agent.state.isStreaming).toBe(false);
		expect(agent.state.error).toBeUndefined();
		const nextAssistant = agent.state.messages.at(-1) as AssistantMessage;
		expect(nextAssistant.stopReason).toBe("stop");
		expect(nextAssistant.content).toEqual([{ type: "text", text: "recovered cleanly" }]);
	});

	it("aborts immediately mid-approval-wait without executing the tool (even if approval handler ignores signal)", async () => {
		let toolExecutions = 0;
		const schema = Type.Object({ value: Type.String() });
		const mutatingTool: AgentTool<typeof schema> = {
			name: "apply_setpoint",
			label: "Apply Setpoint",
			description: "mutating tool",
			parameters: schema,
			async execute() {
				toolExecutions += 1;
				return { content: [{ type: "text", text: "mutated" }] };
			},
		};

		const mock = createMockModel({
			responses: [
				{
					content: [
						toolCallBlock("a1", "apply_setpoint", { value: "50kW" }),
						toolCallBlock("a2", "apply_setpoint", { value: "60kW" }),
					],
				},
				{ content: ["next turn works"] },
			],
		});

		const { promise: approvalEntered, resolve: markApprovalEntered } = Promise.withResolvers<void>();
		let approvalRequests = 0;
		let approvalSignalAborted = false;
		const audit: ToolApprovalAuditRecord[] = [];

		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [mutatingTool] },
			approvalPolicy: { defaultMode: "ask" },
			requestApproval: (_req, signal) => {
				approvalRequests += 1;
				signal?.addEventListener(
					"abort",
					() => {
						approvalSignalAborted = true;
					},
					{ once: true },
				);
				markApprovalEntered();
				// Deliberately hang forever (simulating an unresponsive UI modal).
				return new Promise(() => {});
			},
			onApprovalDecision: (r) => audit.push(r),
		});

		const run = agent.prompt("apply two setpoints");
		await approvalEntered;
		expect(agent.state.isStreaming).toBe(true);

		agent.abort("operator cancelled during approval");
		await run;
		await agent.waitForIdle();

		expect(approvalSignalAborted).toBe(true);
		expect(approvalRequests).toBe(1); // Tool #2 never even requested approval!
		expect(toolExecutions).toBe(0);
		expect(agent.state.isStreaming).toBe(false);
		expect(agent.state.pendingToolCalls.size).toBe(0);
		expect(mock.calls).toHaveLength(1); // No follow-up model call after abort.

		expect(audit).toHaveLength(1);
		expect(audit[0]).toMatchObject({
			toolCallId: "a1",
			toolName: "apply_setpoint",
			outcome: "aborted",
			approved: false,
		});

		// Both tool calls in the aborted turn are paired with error toolResults.
		const results = toolResults(agent.state.messages);
		expect(results).toHaveLength(2);
		expect(results.every((r) => r.isError)).toBe(true);

		// Agent recovers cleanly for the next prompt.
		await agent.prompt("status check");
		expect(agent.state.isStreaming).toBe(false);
		expect(mock.calls).toHaveLength(2);
		const finalMsg = agent.state.messages.at(-1) as AssistantMessage;
		expect(finalMsg.stopReason).toBe("stop");
		expect(finalMsg.content).toEqual([{ type: "text", text: "next turn works" }]);
	});

	it("aborts tool #1 mid-execution via AbortSignal and guarantees tools #2 and #3 never execute", async () => {
		const schema = Type.Object({ step: Type.String() });
		const { promise: tool1Running, resolve: markTool1Running } = Promise.withResolvers<void>();
		let tool1Runs = 0;
		let tool1SawAbort = false;
		let tool2Runs = 0;
		let tool3Runs = 0;
		let lateUpdateEmitted = false;

		const tool1: AgentTool<typeof schema> = {
			name: "step_one",
			label: "Step One",
			description: "long running step 1",
			parameters: schema,
			async execute(_id, _params, signal, onUpdate) {
				tool1Runs += 1;
				return new Promise((_resolve, reject) => {
					const onAbort = () => {
						tool1SawAbort = true;
						// Attempt a late update after abort — core must suppress it.
						queueMicrotask(() => {
							onUpdate?.({ content: [{ type: "text", text: "zombie update" }] });
						});
						reject(new Error("step_one aborted cleanly"));
					};
					if (signal?.aborted) {
						onAbort();
						return;
					}
					signal?.addEventListener("abort", onAbort, { once: true });
					markTool1Running();
				});
			},
		};

		const tool2: AgentTool<typeof schema> = {
			name: "step_two",
			label: "Step Two",
			description: "step 2",
			parameters: schema,
			async execute() {
				tool2Runs += 1;
				return { content: [{ type: "text", text: "step 2 ran" }] };
			},
		};

		const tool3: AgentTool<typeof schema> = {
			name: "step_three",
			label: "Step Three",
			description: "step 3",
			parameters: schema,
			async execute() {
				tool3Runs += 1;
				return { content: [{ type: "text", text: "step 3 ran" }] };
			},
		};

		const mock = createMockModel({
			responses: [
				{
					content: [
						toolCallBlock("c1", "step_one", { step: "1" }),
						toolCallBlock("c2", "step_two", { step: "2" }),
						toolCallBlock("c3", "step_three", { step: "3" }),
					],
				},
				{ content: ["clean follow-up after abort"] },
			],
		});

		const beforeToolCalls: string[] = [];
		const events: AgentEvent[] = [];

		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [tool1, tool2, tool3] },
			beforeToolCall: ({ toolCall }) => {
				beforeToolCalls.push(toolCall.name);
				return undefined;
			},
		});
		const { promise: tool1StartedEvent, resolve: markTool1StartedEvent } = Promise.withResolvers<void>();
		agent.subscribe((ev) => {
			events.push(ev);
			if (ev.type === "tool_execution_start" && ev.toolCallId === "c1") {
				markTool1StartedEvent();
			}
			if (ev.type === "tool_execution_update") {
				lateUpdateEmitted = true;
			}
		});

		const run = agent.prompt("execute 3 steps");
		await Promise.all([tool1Running, tool1StartedEvent]);
		expect(agent.state.isStreaming).toBe(true);
		expect(agent.state.pendingToolCalls.has("c1")).toBe(true);

		agent.abort("stop batch");
		await run;
		await agent.waitForIdle();
		// Flush microtasks to verify no zombie updates leak after completion.
		await Promise.resolve();

		expect(tool1Runs).toBe(1);
		expect(tool1SawAbort).toBe(true);
		expect(tool2Runs).toBe(0);
		expect(tool3Runs).toBe(0);
		expect(beforeToolCalls).toEqual(["step_one"]);
		expect(lateUpdateEmitted).toBe(false);
		expect(agent.state.isStreaming).toBe(false);
		expect(agent.state.pendingToolCalls.size).toBe(0);
		expect(mock.calls).toHaveLength(1);

		const results = toolResults(agent.state.messages);
		expect(results).toHaveLength(3);
		expect(results.map((r) => r.toolCallId)).toEqual(["c1", "c2", "c3"]);
		expect(results.every((r) => r.isError)).toBe(true);
		expect(results[1]?.details).toMatchObject({ aborted: true, notExecuted: true });
		expect(results[2]?.details).toMatchObject({ aborted: true, notExecuted: true });

		// Next prompt succeeds cleanly without stale unpaired tool calls.
		await agent.prompt("new task");
		expect(agent.state.isStreaming).toBe(false);
		expect(mock.calls).toHaveLength(2);
		const last = agent.state.messages.at(-1) as AssistantMessage;
		expect(last.stopReason).toBe("stop");
		expect(last.content).toEqual([{ type: "text", text: "clean follow-up after abort" }]);
		expect(events.filter((e) => e.type === "agent_end")).toHaveLength(2);
	});

	it("unblocks promptly even if an in-flight tool ignores AbortSignal and hangs", async () => {
		const schema = Type.Object({ value: Type.String() });
		const { promise: toolEntered, resolve: markToolEntered } = Promise.withResolvers<void>();
		let tool2Runs = 0;

		const stubbornTool: AgentTool<typeof schema> = {
			name: "stubborn_tool",
			label: "Stubborn",
			description: "ignores signal",
			parameters: schema,
			execute() {
				markToolEntered();
				return new Promise(() => {});
			},
		};
		const secondTool: AgentTool<typeof schema> = {
			name: "second_tool",
			label: "Second",
			description: "never runs",
			parameters: schema,
			async execute() {
				tool2Runs += 1;
				return { content: [{ type: "text", text: "should not run" }] };
			},
		};

		const mock = createMockModel({
			responses: [
				{
					content: [
						toolCallBlock("s1", "stubborn_tool", { value: "hang" }),
						toolCallBlock("s2", "second_tool", { value: "skip" }),
					],
				},
			],
		});

		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model, tools: [stubbornTool, secondTool] },
		});

		const run = agent.prompt("hang forever");
		await toolEntered;
		agent.abort("hard cancel");
		await run;
		await agent.waitForIdle();

		expect(tool2Runs).toBe(0);
		expect(agent.state.isStreaming).toBe(false);
		expect(agent.state.pendingToolCalls.size).toBe(0);
		const results = toolResults(agent.state.messages);
		expect(results).toHaveLength(2);
		expect(results.every((r) => r.isError)).toBe(true);
	});
});
