/**
 * ezc-core agentLoop conformance.
 * Scenarios match omp keep-list titles; bodies use ezcross fixtures only.
 *
 * Design credit: oh-my-pi agent loop contracts (MIT) — no source lines copied.
 */

import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import {
	agentLoopContinue,
	STREAM_INTERRUPTED_AFTER_CONTENT_STOP_DETAIL,
	TERMINAL_TOOL_RESULT_ABORT_REASON,
	type AgentContext,
	type AgentEvent,
	type AgentTool,
} from "@ezcross/ezc-core";
import type { AssistantMessage, Context, Message } from "@ezcross/ezc-ai";
import { AssistantMessageEventStreamImpl } from "@ezcross/ezc-ai";
import {
	allEvents,
	asLlmMessages,
	assistantTurn,
	blankContext,
	countKind,
	drainContinue,
	drainLoop,
	eventKinds,
	findEvent,
	firstToolResultText,
	lastAssistant,
	makeEchoTool,
	makeWriteTool,
	promptedContext,
	rolesOf,
	toolCallBlock,
	toolResults,
	userTurn,
} from "./helpers.ts";
import { createMockModel } from "./mock.ts";

describe("agentLoop with AgentMessage", () => {
	it("should emit events with AgentMessage types", async () => {
		const { events, messages } = await drainLoop(
			[userTurn("ping")],
			promptedContext("helpful assistant"),
			{},
			[{ content: ["pong"] }],
		);

		expect(messages.length).toBe(2);
		expect(messages[0]!.role).toBe("user");
		expect(messages[1]!.role).toBe("assistant");
		const kinds = eventKinds(events);
		expect(kinds).toContain("agent_start");
		expect(kinds).toContain("turn_start");
		expect(kinds).toContain("message_start");
		expect(kinds).toContain("message_end");
		expect(kinds).toContain("turn_end");
		expect(kinds).toContain("agent_end");
	});

	it("emits an aborted assistant message when cancellation happens before provider events", async () => {
		const ctl = new AbortController();
		const mock = createMockModel();
		const { agentLoop } = await import("@ezcross/ezc-core");
		const stream = agentLoop(
			[userTurn("cancel-me")],
			promptedContext("helpful assistant"),
			{ model: mock.model, convertToLlm: asLlmMessages },
			ctl.signal,
			() => new AssistantMessageEventStreamImpl(),
		);
		queueMicrotask(() => ctl.abort());
		const captured: AgentEvent[] = [];
		for await (const ev of stream) captured.push(ev);
		const transcript = await stream.result();
		const tail = transcript[transcript.length - 1]!;
		expect(tail.role).toBe("assistant");
		expect(lastAssistant(transcript).stopReason).toBe("aborted");
		expect(lastAssistant(transcript).errorMessage).toBe("Request was aborted");
		expect(eventKinds(captured)).toContain("agent_end");
	});

	it("does not wait for provider iterator cleanup when aborting a stalled response", async () => {
		let iteratorClosed = false;
		const stuck = {
			result: () => new Promise<AssistantMessage>(() => {}),
			[Symbol.asyncIterator]: () => ({
				next: () => new Promise<IteratorResult<never>>(() => {}),
				return: () => {
					iteratorClosed = true;
					return Promise.resolve({ value: undefined, done: true as const });
				},
			}),
		};
		const abortCtl = new AbortController();
		const { agentLoop } = await import("@ezcross/ezc-core");
		const mock = createMockModel();
		const stream = agentLoop(
			[userTurn("stall")],
			promptedContext("helpful assistant"),
			{ model: mock.model, convertToLlm: asLlmMessages },
			abortCtl.signal,
			() => stuck as never,
		);
		queueMicrotask(() => abortCtl.abort("custom-cancel"));
		const seen: AgentEvent[] = [];
		for await (const ev of stream) seen.push(ev);
		const out = await stream.result();
		expect(out.at(-1)?.role).toBe("assistant");
		expect(lastAssistant(out).stopReason).toBe("aborted");
		expect(iteratorClosed).toBe(false);
		expect(eventKinds(seen)).toContain("agent_end");
	});

	it("surfaces a custom abort reason on the synthesized aborted message", async () => {
		const abortCtl = new AbortController();
		const { agentLoop } = await import("@ezcross/ezc-core");
		const mock = createMockModel({ responses: [{ hang: true }] });
		const stream = agentLoop(
			[userTurn("hang")],
			blankContext(),
			{ model: mock.model, convertToLlm: asLlmMessages },
			abortCtl.signal,
			mock.stream,
		);
		queueMicrotask(() => abortCtl.abort("deadline exceeded"));
		const out = await stream.result();
		const tail = lastAssistant(out);
		expect(tail.stopReason).toBe("aborted");
		expect(tail.errorMessage).toBe("deadline exceeded");
	});

	it("should apply transformContext before convertToLlm", async () => {
		const history: AgentContext = {
			systemPrompt: ["helpful assistant"],
			messages: [
				userTurn("m1"),
				assistantTurn([{ type: "text", text: "a1" }]),
				userTurn("m2"),
				assistantTurn([{ type: "text", text: "a2" }]),
			],
			tools: [],
		};
		let pruned: AgentMessageLike[] = [];
		let llmView: Message[] = [];
		type AgentMessageLike = (typeof history.messages)[number];

		await drainLoop(
			[userTurn("m3")],
			history,
			{
				transformContext: async (msgs) => {
					pruned = msgs.slice(-2);
					return pruned;
				},
				convertToLlm: (msgs) => {
					llmView = asLlmMessages(msgs);
					return llmView;
				},
			},
			[{ content: ["ok"] }],
		);

		expect(pruned).toHaveLength(2);
		expect(llmView).toHaveLength(2);
	});

	it("provides tool call batch context", async () => {
		const batchMeta: Array<{ index: number; total: number }> = [];
		// custom execute captures batch meta
		const schema = Type.Object({ value: Type.String() });
		const capturing: AgentTool = {
			name: "echo",
			label: "Echo",
			description: "echo",
			parameters: schema,
			async execute(_id, params, _sig, _upd, ctx) {
				if (ctx?.toolCall) {
					batchMeta.push({ index: ctx.toolCall.index, total: ctx.toolCall.total });
				}
				return {
					content: [{ type: "text", text: (params as { value: string }).value }],
					details: params,
				};
			},
		};

		await drainLoop(
			[userTurn("batch")],
			blankContext([capturing]),
			{},
			[
				{
					content: [
						toolCallBlock("c0", "echo", { value: "one" }),
						toolCallBlock("c1", "echo", { value: "two" }),
					],
				},
				{ content: ["finished"] },
			],
		);

		expect(batchMeta).toEqual([
			{ index: 0, total: 2 },
			{ index: 1, total: 2 },
		]);
	});

	it("surfaces validation error for malformed JSON parse sentinels without leaking __rawJson", async () => {
		const brokenArgs = {
			__parseError: "Unexpected token",
			__rawJson: "{bad",
		} as unknown as Record<string, unknown>;

		const { messages } = await drainLoop(
			[userTurn("validate")],
			blankContext([makeEchoTool()]),
			{},
			[
				{ content: [toolCallBlock("bad-1", "echo", brokenArgs)] },
				{ content: ["recovered"] },
			],
		);

		const tr = toolResults(messages)[0];
		expect(tr?.role).toBe("toolResult");
		expect(tr && tr.role === "toolResult" && tr.isError).toBe(true);
		expect(firstToolResultText(messages)).toContain("not valid JSON");
		expect(JSON.stringify(tr)).not.toContain("__rawJson");
	});

	it("reports malformed JSON to the model instead of running a lenient tool with empty args", async () => {
		let ran = false;
		const tool = makeEchoTool({ onRun: () => { ran = true; } });
		const brokenArgs = {
			__parseError: "bad",
			__rawJson: "{",
		} as unknown as Record<string, unknown>;

		await drainLoop(
			[userTurn("no-run")],
			blankContext([tool]),
			{},
			[
				{ content: [toolCallBlock("bad-2", "echo", brokenArgs)] },
				{ content: ["next"] },
			],
		);

		expect(ran).toBe(false);
	});

	it("runs completed tool calls after a transient stream_read_error", async () => {
		const ran: string[] = [];
		const tool = makeEchoTool({ onRun: (p) => { ran.push(p.value); } });

		const { messages, mock } = await drainLoop(
			[userTurn("recover")],
			blankContext([tool]),
			{},
			[
				{
					content: [toolCallBlock("r1", "echo", { value: "hello" })],
					stopReason: "error",
					errorMessage: "Error Code stream_read_error: stream_read_error",
				},
				{ content: ["done after recovery"] },
			],
		);

		expect(ran).toEqual(["hello"]);
		expect(mock.calls).toHaveLength(2);
		expect(rolesOf(messages)).toEqual(["user", "assistant", "toolResult", "assistant"]);
		const recovered = messages[1] as AssistantMessage;
		expect(recovered.stopReason).toBe("toolUse");
		expect(recovered.stopDetails?.type).toBe(STREAM_INTERRUPTED_AFTER_CONTENT_STOP_DETAIL);
	});

	it("labels the synthetic tool result for a provider-error turn as not-executed and preserves the upstream error", async () => {
		let ran = false;
		const tool = makeEchoTool({ onRun: () => { ran = true; } });

		const { messages } = await drainLoop(
			[userTurn("provider-fail")],
			blankContext([tool]),
			{},
			[
				{
					content: [toolCallBlock("e1", "echo", { value: "x" })],
					stopReason: "error",
					errorMessage: "provider 500 boom",
				},
			],
		);

		expect(ran).toBe(false);
		const tr = toolResults(messages)[0];
		expect(tr && tr.role === "toolResult" && tr.isError).toBe(true);
		expect(JSON.stringify(tr?.details)).toContain("notExecuted");
		expect(firstToolResultText(messages)).toContain("provider 500 boom");
	});

	it("drops incomplete tool calls when assistant aborts before toolcall_end", async () => {
		const ran: string[] = [];
		const tool = makeEchoTool({ onRun: (p) => { ran.push(p.value); } });

		const { messages } = await drainLoop(
			[userTurn("partial-call")],
			blankContext([tool]),
			{},
			[
				{
					content: [
						toolCallBlock("done-1", "echo", { value: "ok" }),
						toolCallBlock("partial-1", "echo", { value: "partial" }, { incomplete: true }),
					],
					stopReason: "aborted",
					errorMessage: "aborted mid-stream",
				},
			],
		);

		const assistant = lastAssistant(messages);
		const callIds = assistant.content
			.filter((b) => b.type === "toolCall")
			.map((b) => (b.type === "toolCall" ? b.id : ""));
		expect(callIds.includes("partial-1")).toBe(false);
	});

	it("refreshes tools and system prompt between same-turn model calls", async () => {
		const snapshots: Array<{ system: string[]; tools: string[] }> = [];
		const toolA = makeEchoTool({ name: "a", label: "A" });
		const toolB = makeEchoTool({ name: "b", label: "B" });
		const ctx = blankContext([toolA]);
		ctx.systemPrompt = ["v1"];
		let round = 0;

		await drainLoop(
			[userTurn("refresh")],
			ctx,
			{
				syncContextBeforeModelCall: (live) => {
					round += 1;
					if (round === 2) {
						live.systemPrompt = ["v2"];
						live.tools = [toolB];
					}
				},
				transformProviderContext: (providerCtx) => {
					snapshots.push({
						system: [...(providerCtx.systemPrompt ?? [])],
						tools: (providerCtx.tools ?? []).map((t) => t.name),
					});
					return providerCtx;
				},
			},
			[
				{ content: [toolCallBlock("t1", "a", { value: "1" })] },
				{ content: ["done"] },
			],
		);

		expect(snapshots).toHaveLength(2);
		expect(snapshots[0]).toEqual({ system: ["v1"], tools: ["a"] });
		expect(snapshots[1]).toEqual({ system: ["v2"], tools: ["b"] });
	});
});

describe("agentLoop pre-model-call gate", () => {
	it("gates the provider-bound context before opening the initial turn", async () => {
		const steerOnce = userTurn("queued-steer");
		const extraUser = userTurn("provider-extra") as Message;
		const opening = [userTurn("open")];
		let steerPending = true;
		let seenGate: Context | undefined;

		const { events, mock } = await drainLoop(
			opening,
			{ systemPrompt: ["stale"], messages: [], tools: [] },
			{
				getSteeringMessages: async () => {
					if (!steerPending) return [];
					steerPending = false;
					return [steerOnce];
				},
				syncContextBeforeModelCall: (live) => {
					live.systemPrompt = ["fresh"];
				},
				transformProviderContext: (providerCtx) => ({
					...providerCtx,
					systemPrompt: [...(providerCtx.systemPrompt ?? []), "provider"],
					messages: [...providerCtx.messages, extraUser],
				}),
				beforeModelCall: (bound) => {
					seenGate = bound;
					return { stop: true, reason: "over budget" };
				},
			},
			[{ content: ["must-not-run"] }],
		);

		expect(seenGate?.systemPrompt).toEqual(["fresh", "provider"]);
		expect(seenGate?.messages.at(-1)).toEqual(extraUser);
		expect(opening).toHaveLength(1);
		// omp: prompt + deferred steer only (no synthetic stop assistant when turn never opened)
		expect(countKind(events, "message_end")).toBe(2);
		expect(countKind(events, "turn_start")).toBe(0);
		expect(countKind(events, "turn_end")).toBe(0);
		expect(mock.calls).toHaveLength(0);
	});

	it("balances the synthetic error turn when the gate throws", async () => {
		const { events, messages } = await drainLoop(
			[userTurn("gate-throw")],
			blankContext(),
			{
				beforeModelCall: () => {
					throw new Error("gate failed");
				},
			},
			[{ content: ["must-not-run"] }],
		);

		expect(countKind(events, "turn_start")).toBe(1);
		expect(countKind(events, "turn_end")).toBe(1);
		expect(countKind(events, "agent_end")).toBe(1);
		const assistant = lastAssistant(messages);
		expect(assistant.stopReason).toBe("error");
		expect(assistant.errorMessage).toContain("gate failed");
	});

	it("stops before the provider call and closes the open turn", async () => {
		const { events, mock } = await drainLoop(
			[userTurn("halt")],
			blankContext(),
			{
				beforeModelCall: () => ({ stop: true, reason: "halt" }),
			},
			[{ content: ["no"] }],
		);

		expect(mock.calls).toHaveLength(0);
		expect(countKind(events, "turn_start")).toBe(0);
		expect(eventKinds(events)).toContain("agent_end");
	});

	it("proceeds when the gate returns undefined", async () => {
		const { messages, mock } = await drainLoop(
			[userTurn("allow")],
			blankContext(),
			{ beforeModelCall: () => undefined },
			[{ content: ["ok"] }],
		);

		expect(mock.calls).toHaveLength(1);
		expect(rolesOf(messages)).toContain("assistant");
	});
});

describe("agentLoopContinue with AgentMessage", () => {
	it("should throw when context has no messages", () => {
		expect(() =>
			agentLoopContinue(blankContext(), {
				model: createMockModel().model,
				convertToLlm: asLlmMessages,
			}),
		).toThrow("Cannot continue: no messages in context");
	});

	it("should continue from existing context without emitting user message events", async () => {
		const ctx: AgentContext = {
			systemPrompt: [""],
			messages: [userTurn("already-in-history")],
			tools: [],
		};
		const { events, messages } = await drainContinue(ctx, {}, [{ content: ["continued"] }]);

		expect(rolesOf(messages).includes("user")).toBe(false);
		expect(rolesOf(messages)).toContain("assistant");
		const userStarts = allEvents(events, "message_start").filter((ev) => ev.message.role === "user");
		expect(userStarts).toHaveLength(0);
	});

	it("blocks tool execution when beforeToolCall returns block", async () => {
		const ran: string[] = [];
		const tool = makeEchoTool({ onRun: (p) => { ran.push(p.value); } });

		const { events } = await drainLoop(
			[userTurn("block-me")],
			blankContext([tool]),
			{
				beforeToolCall: async () => ({ block: true, reason: "policy: blocked" }),
			},
			[
				{ content: [toolCallBlock("b1", "echo", { value: "hello" })] },
				{ content: ["after"] },
			],
		);

		expect(ran).toEqual([]);
		const end = findEvent(events, "tool_execution_end");
		expect(end).toBeDefined();
		expect(end?.isError).toBe(true);
		expect(JSON.stringify(end?.result)).toContain("policy: blocked");
	});

	it("passes beforeToolCall args mutations into tool.execute without revalidation", async () => {
		const ran: Array<string | number> = [];
		const schema = Type.Object({ value: Type.String() });
		const tool: AgentTool = {
			name: "echo",
			label: "Echo",
			description: "echo",
			parameters: schema,
			async execute(_id, params) {
				ran.push((params as { value: string | number }).value);
				return {
					content: [{ type: "text", text: String((params as { value: unknown }).value) }],
					details: params,
				};
			},
		};

		await drainLoop(
			[userTurn("mutate")],
			blankContext([tool]),
			{
				beforeToolCall: async ({ args }) => {
					(args as { value: string | number }).value = 123;
					return undefined;
				},
			},
			[
				{ content: [toolCallBlock("m1", "echo", { value: "hello" })] },
				{ content: ["done"] },
			],
		);

		expect(ran).toEqual([123]);
	});

	it("applies beforeToolCall args replacement to execution, events, and the assistant message", async () => {
		const ran: string[] = [];
		const tool = makeEchoTool({ onRun: (p) => { ran.push(p.value); } });

		const { events, messages } = await drainLoop(
			[userTurn("replace-args")],
			blankContext([tool]),
			{
				beforeToolCall: async () => ({ args: { value: "revised" } }),
			},
			[
				{ content: [toolCallBlock("r1", "echo", { value: "original" })] },
				{ content: ["done"] },
			],
		);

		expect(ran).toEqual(["revised"]);
		const start = findEvent(events, "tool_execution_start");
		expect(start?.args).toEqual({ value: "revised" });
		const assistant = messages.find((m) => m.role === "assistant");
		const call =
			assistant?.role === "assistant"
				? assistant.content.find((b) => b.type === "toolCall")
				: undefined;
		expect(call && call.type === "toolCall" && call.arguments).toEqual({ value: "revised" });
	});

	it("rejects a beforeToolCall args replacement that fails schema validation", async () => {
		let ran = false;
		const tool = makeEchoTool({ onRun: () => { ran = true; } });

		const { messages } = await drainLoop(
			[userTurn("bad-replace")],
			blankContext([tool]),
			{
				beforeToolCall: async () => ({
					args: { value: 99 } as unknown as Record<string, unknown>,
				}),
			},
			[
				{ content: [toolCallBlock("x1", "echo", { value: "ok" })] },
				{ content: ["done"] },
			],
		);

		expect(ran).toBe(false);
		const tr = toolResults(messages)[0];
		expect(tr && tr.role === "toolResult" && tr.isError).toBe(true);
	});

	it("afterToolCall overrides content and isError on the emitted tool result", async () => {
		const tool = makeEchoTool();

		const { events } = await drainLoop(
			[userTurn("rewrite-result")],
			blankContext([tool]),
			{
				afterToolCall: async () => ({
					content: [{ type: "text", text: "rewritten" }],
					isError: true,
				}),
			},
			[
				{ content: [toolCallBlock("a1", "echo", { value: "hello" })] },
				{ content: ["done"] },
			],
		);

		const end = findEvent(events, "tool_execution_end");
		expect(end?.isError).toBe(true);
		expect(end?.result).toMatchObject({
			content: [{ type: "text", text: "rewritten" }],
			details: { value: "hello" },
		});
	});

	it("runs afterToolCall for a completed result even when the run aborts before the hook", async () => {
		const ctl = new AbortController();
		let afterSaw = false;
		const tool = makeEchoTool();

		await drainLoop(
			[userTurn("after-abort")],
			blankContext([tool]),
			{
				afterToolCall: async () => {
					afterSaw = true;
					ctl.abort();
					return undefined;
				},
			},
			[
				{ content: [toolCallBlock("a1", "echo", { value: "x" })] },
				{ content: ["no"] },
			],
			ctl.signal,
		);

		expect(afterSaw).toBe(true);
	});

	it("stops after a post-tool hook marks the completed result terminal", async () => {
		const ctl = new AbortController();
		const tool = makeEchoTool();

		const { events, mock } = await drainLoop(
			[userTurn("terminal")],
			blankContext([tool]),
			{
				afterToolCall: async () => {
					ctl.abort(TERMINAL_TOOL_RESULT_ABORT_REASON);
					return undefined;
				},
			},
			[
				{ content: [toolCallBlock("term-1", "echo", { value: "done" })] },
				{ content: ["must not be reached"] },
			],
			ctl.signal,
		);

		expect(mock.calls).toHaveLength(1);
		expect(findEvent(events, "tool_execution_end")).toBeDefined();
		const abortedAssistant = allEvents(events, "message_end").some(
			(ev) =>
				ev.message.role === "assistant" &&
				(ev.message as AssistantMessage).stopReason === "aborted",
		);
		expect(abortedAssistant).toBe(false);
	});

	it("runs onTurnEnd for a terminal-yield turn without a spent abort signal", async () => {
		const ctl = new AbortController();
		const tool = makeEchoTool({ name: "yield", label: "Yield" });
		const turnNotes: Array<{ willContinue: boolean | undefined; signalAborted: boolean }> = [];

		const { mock } = await drainLoop(
			[userTurn("yield-turn")],
			blankContext([tool]),
			{
				afterToolCall: async () => {
					ctl.abort(TERMINAL_TOOL_RESULT_ABORT_REASON);
					return undefined;
				},
				onTurnEnd: (_msgs, signal, ctx) => {
					turnNotes.push({
						willContinue: ctx?.willContinue,
						signalAborted: signal?.aborted === true,
					});
				},
			},
			[
				{ content: [toolCallBlock("y1", "yield", { value: "final answer" })] },
				{ content: ["must not be reached"] },
			],
			ctl.signal,
		);

		expect(mock.calls).toHaveLength(1);
		expect(turnNotes).toEqual([{ willContinue: false, signalAborted: false }]);
	});

	it("surfaces afterToolCall errors as a tool error result", async () => {
		const tool = makeEchoTool();

		const { messages } = await drainLoop(
			[userTurn("after-throws")],
			blankContext([tool]),
			{
				afterToolCall: async () => {
					throw new Error("hook boom");
				},
			},
			[
				{ content: [toolCallBlock("h1", "echo", { value: "x" })] },
				{ content: ["done"] },
			],
		);

		const tr = toolResults(messages)[0];
		expect(tr && tr.role === "toolResult" && tr.isError).toBe(true);
		expect(JSON.stringify(tr)).toContain("hook boom");
	});

	it("skips tool calls when the assistant turn was truncated by max_tokens (stop_reason: length) and tells the model to chunk", async () => {
		const wrote: Array<{ path: string; content: string }> = [];
		const writeTool = makeWriteTool((p) => wrote.push(p));
		const truncated = "line 1\nline 2\n... (cut off mid-string";

		const { messages, mock } = await drainLoop(
			[userTurn("big-write")],
			blankContext([writeTool]),
			{},
			[
				{
					content: [
						toolCallBlock("w1", "write", {
							path: "/tmp/huge.ts",
							content: truncated,
						}),
					],
					stopReason: "length",
				},
				{ content: ["ok, I will split the write into smaller chunks"] },
			],
		);

		expect(wrote).toEqual([]);
		const tr = toolResults(messages)[0];
		expect(tr && tr.role === "toolResult" && tr.isError).toBe(true);
		expect(firstToolResultText(messages)).toContain("output token limit");
		expect(firstToolResultText(messages)).toMatch(/chunk/i);
		expect(mock.calls.length).toBeGreaterThanOrEqual(1);
	});
});
