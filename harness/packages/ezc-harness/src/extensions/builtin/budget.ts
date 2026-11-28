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

export function budgetExtension(limits: BudgetLimits, usage: BudgetUsage = { turns: 0, inputTokens: 0, outputTokens: 0 }): ExtensionFactory {
	return pi => {
		pi.on("turn_end", (event, ctx) => {
			usage.turns += 1;
			usage.inputTokens += event.message.usage.input;
			usage.outputTokens += event.message.usage.output;
			const reason =
				usage.turns >= limits.maxTurns
					? "budget_turns"
					: usage.inputTokens + usage.outputTokens >= limits.maxTokens
						? "budget_tokens"
						: undefined;
			if (!reason) return;
			pi.appendEntry("budget_exceeded", { reason, limits, usage: { ...usage } });
			ctx.stop(reason);
		});
	};
}
