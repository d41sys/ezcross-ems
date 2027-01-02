/**
 * Budget extension: ends the run when turn or token limits are reached.
 * EMS-specific (no omp counterpart); uses the omp-style ExtensionAPI.
 */

import type { ExtensionFactory } from "../types.ts";

export interface BudgetLimits {
	maxTurns: number;
	/** Input + output tokens summed over the run's assistant messages. */
	maxTokens: number;
}

export interface BudgetUsage {
	turns: number;
	inputTokens: number;
	outputTokens: number;
}

function normalizeLimit(value: unknown): number {
	if (typeof value !== "number" || Number.isNaN(value) || value <= 0) return 0;
	return Number.isFinite(value) ? Math.floor(value) : Number.POSITIVE_INFINITY;
}

function sanitizeCounter(value: unknown): number {
	if (typeof value !== "number" || Number.isNaN(value) || value < 0) return 0;
	return value;
}

export function budgetExtension(limits: BudgetLimits, usage?: BudgetUsage): ExtensionFactory {
	const normalizedLimits: BudgetLimits = {
		maxTurns: normalizeLimit(limits?.maxTurns),
		maxTokens: normalizeLimit(limits?.maxTokens),
	};
	return pi => {
		// Each session gets its own counters unless the caller explicitly shares a `usage` object.
		const state: BudgetUsage = usage ?? { turns: 0, inputTokens: 0, outputTokens: 0 };
		state.turns = sanitizeCounter(state.turns);
		state.inputTokens = sanitizeCounter(state.inputTokens);
		state.outputTokens = sanitizeCounter(state.outputTokens);

		pi.on("turn_end", (event, ctx) => {
			state.turns = sanitizeCounter(state.turns) + 1;
			state.inputTokens = sanitizeCounter(state.inputTokens) + sanitizeCounter(event?.message?.usage?.input);
			state.outputTokens = sanitizeCounter(state.outputTokens) + sanitizeCounter(event?.message?.usage?.output);
			const totalTokens = state.inputTokens + state.outputTokens;
			const reason =
				state.turns >= normalizedLimits.maxTurns
					? "budget_turns"
					: totalTokens >= normalizedLimits.maxTokens
						? "budget_tokens"
						: undefined;
			if (!reason) return;
			pi.appendEntry("budget_exceeded", { reason, limits: { ...normalizedLimits }, usage: { ...state } });
			ctx.stop(reason);
		});
		// The limits are of one run, and a chat is many.
		pi.on("agent_end", () => {
			state.turns = 0;
			state.inputTokens = 0;
			state.outputTokens = 0;
		});
	};
}
