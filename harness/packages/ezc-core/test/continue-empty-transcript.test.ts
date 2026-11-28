/**
 * Agent.continue() on empty transcript — rewritten from omp scenarios.
 */

import { describe, expect, it } from "bun:test";
import { Agent } from "@ezcross/ezc-core";
import { userTurn, asLlmMessages } from "./helpers.ts";
import { createMockModel } from "./mock.ts";

describe("Agent.continue() on an empty transcript", () => {
	it("runs a queued steer as the opening turn and drains the queue", async () => {
		const mock = createMockModel({ responses: [{ content: ["from steer"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		agent.steer(userTurn("steered open"));
		await agent.continue();
		expect(mock.calls).toHaveLength(1);
		expect(agent.peekSteeringQueue()).toHaveLength(0);
		expect(agent.state.messages.some((m) => JSON.stringify(m).includes("steered open"))).toBe(true);
		expect(agent.state.messages.some((m) => JSON.stringify(m).includes("from steer"))).toBe(true);
	});

	it("runs a queued follow-up as the opening turn and drains the queue", async () => {
		const mock = createMockModel({ responses: [{ content: ["from follow"] }] });
		const agent = new Agent({
			streamFn: mock.stream,
			convertToLlm: asLlmMessages,
			initialState: { model: mock.model },
		});
		agent.followUp(userTurn("follow open"));
		await agent.continue();
		expect(mock.calls).toHaveLength(1);
		expect(agent.peekFollowUpQueue()).toHaveLength(0);
		expect(agent.state.messages.some((m) => JSON.stringify(m).includes("follow open"))).toBe(true);
	});

	it("still throws when the transcript is empty and nothing is queued", async () => {
		const agent = new Agent({
			streamFn: createMockModel().stream,
			convertToLlm: asLlmMessages,
		});
		await expect(agent.continue()).rejects.toThrow(/no messages/i);
	});
});
