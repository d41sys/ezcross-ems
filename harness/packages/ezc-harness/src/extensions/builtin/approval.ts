/**
 * Approval extension: maps a tool's `level` to allow / approve / deny.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent tools/approval — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import { isToolLevel, type ToolLevel } from "../../tool.ts";
import type { ExtensionFactory } from "../types.ts";

export type ApprovalPolicy = "allow" | "prompt" | "deny";

/** §7.1: reads run freely, server computations and task writes ask, actuation is refused in v1. */
export const LEVEL_POLICY: Readonly<Record<ToolLevel, ApprovalPolicy>> = {
	read: "allow",
	simulate: "prompt",
	write_task: "prompt",
	dispatch: "deny",
};

export function approvalExtension(policy: Readonly<Record<ToolLevel, ApprovalPolicy>> = LEVEL_POLICY): ExtensionFactory {
	return pi => {
		pi.on("session_start", () => {
			const bad = pi.getAllTools().filter(tool => !isToolLevel(tool.level));
			if (bad.length > 0) {
				const names = bad.map(tool => `${tool.name} (level ${JSON.stringify(tool.level)})`).join(", ");
				throw new Error(`Tools with unknown authority level: ${names}`);
			}
		});

		pi.on("tool_call", async (event, ctx) => {
			const tool = pi.getAllTools().find(candidate => candidate.name === event.toolName);
			// Unknown tool names are rejected by the core loop itself.
			if (!tool) return undefined;
			if (!isToolLevel(tool.level)) {
				return { block: true, reason: `${event.toolName} has no valid authority level` };
			}
			const decision = policy[tool.level];
			if (decision === "allow") return undefined;
			if (decision === "deny") {
				return { block: true, reason: `${event.toolName} (${tool.level}) is not permitted in this session` };
			}
			const verdict = await ctx.requestApproval({
				toolCallId: event.toolCallId,
				toolName: event.toolName,
				level: tool.level,
				input: event.input,
			}, event.signal);
			if (verdict.approved) return undefined;
			const why = verdict.reason ? `: ${verdict.reason}` : "";
			return { block: true, reason: `The user declined ${event.toolName}${why}` };
		});
	};
}
