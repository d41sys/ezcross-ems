/**
 * Trailing stream finalization (no done/error terminal event).
 * Same scenarios as omp keep-list; ezcross fixtures only.
 */

import { describe, expect, it } from "bun:test";
import {
	allEvents,
	blankContext,
	drainLoop,
	lastAssistant,
	makeEchoTool,
	toolCallBlock,
	toolResults,
	userTurn,
} from "./helpers.ts";

describe("trailing finalization without done/error events", () => {
	it("emits message_start and message_end for a zero-event trailing turn", async () => {
		const { events } = await drainLoop(
			[userTurn("quiet-please")],
			blankContext(),
			{},
			[{ content: ["quiet"], trailingNoDone: true }],
		);

		const assistantCloses = allEvents(events, "message_end").filter(
			(ev) => ev.message.role === "assistant",
		);
		expect(assistantCloses.length).toBeGreaterThanOrEqual(1);
		expect(allEvents(events, "message_start").length).toBeGreaterThan(0);
	});

	it("keeps the zero-event trailing turn in the provider-replay context", async () => {
		const { messages } = await drainLoop(
			[userTurn("keep-trail")],
			blankContext(),
			{},
			[
				{ content: ["first"], trailingNoDone: true },
				{ content: ["second"] },
			],
		);

		const assistant = lastAssistant(messages);
		expect(assistant).toBeDefined();
		expect(assistant.content).toContainEqual({ type: "text", text: "first" });
	});
});

describe("trailing finalization of a transient stream error after completed tool calls", () => {
	it("dispatches completed tool calls like the done/error-event path", async () => {
		const ran: string[] = [];
		const tool = makeEchoTool({ onRun: (p) => { ran.push(p.value); } });

		const { messages } = await drainLoop(
			[userTurn("trail-tools")],
			blankContext([tool]),
			{},
			[
				{
					content: [toolCallBlock("t1", "echo", { value: "go" })],
					trailingNoDone: true,
					stopReason: "toolUse",
				},
				{ content: ["after"] },
			],
		);

		expect(ran).toEqual(["go"]);
		expect(toolResults(messages).length).toBe(1);
	});

	it("drops a tool call that never finished streaming instead of dispatching it", async () => {
		const ran: string[] = [];
		const tool = makeEchoTool({ onRun: (p) => { ran.push(p.value); } });

		await drainLoop(
			[userTurn("drop-partial")],
			blankContext([tool]),
			{},
			[
				{
					content: [
						toolCallBlock("ok", "echo", { value: "a" }),
						toolCallBlock("partial", "echo", { value: "b" }, { incomplete: true }),
					],
					trailingNoDone: true,
					stopReason: "toolUse",
				},
				{ content: ["done"] },
			],
		);

		expect(ran).toEqual(["a"]);
	});
});

