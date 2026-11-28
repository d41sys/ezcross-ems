/**
 * EMS tool contract (architecture §7.1): an ezc-core AgentTool plus an
 * authority `level`, a `replay` flag and a typed result envelope.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent (tool definitions) — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-harness; no omp source copied verbatim.
 */

import type { AgentTool, AgentToolResult } from "@ezcross/ezc-core";
import type { Static, TSchema } from "@sinclair/typebox";

/** Authority a tool needs. Drives the approval policy (§7.1). */
export type ToolLevel = "read" | "simulate" | "write_task" | "dispatch";
export const TOOL_LEVELS: readonly ToolLevel[] = ["read", "simulate", "write_task", "dispatch"];

/** `safe`: re-running yields an equivalent answer, so stale copies may be evicted. */
export type ToolReplay = "safe" | "never";

export type ToolOutcome = "ok" | "infeasible" | "failed" | "not_better_than_baseline" | "blocked";

/** What every EMS tool returns; serialized as JSON text for the model, kept typed in `details`. */
export interface ToolEnvelope<TData = unknown> {
	outcome: ToolOutcome;
	data: TData;
	/** Physical units of numeric fields in `data`, keyed by field name. */
	units?: Record<string, string>;
	/** Short next-step advice for the model. */
	hint?: string;
}

/** Parameters are erased to the core's schema type so tools of different shapes share one list. */
export interface EzcTool extends AgentTool {
	level: ToolLevel;
	replay: ToolReplay;
}

export function isToolLevel(value: unknown): value is ToolLevel {
	return typeof value === "string" && (TOOL_LEVELS as readonly string[]).includes(value);
}

export function envelopeOf(result: AgentToolResult): ToolEnvelope | undefined {
	const details = result.details as Partial<ToolEnvelope> | undefined;
	return details && typeof details === "object" && typeof details.outcome === "string"
		? (details as ToolEnvelope)
		: undefined;
}

/** Turn an envelope into the core tool result. Only `failed` marks the call as an error. */
export function toToolResult(envelope: ToolEnvelope): AgentToolResult<ToolEnvelope> {
	return {
		content: [{ type: "text", text: JSON.stringify(envelope) }],
		details: envelope,
		isError: envelope.outcome === "failed",
	};
}

export interface EzcToolSpec<TParameters extends TSchema> {
	name: string;
	label?: string;
	description: string;
	parameters: TParameters;
	level: ToolLevel;
	replay: ToolReplay;
	run: (params: Static<TParameters>, signal?: AbortSignal) => Promise<ToolEnvelope>;
}

/**
 * Build an EzcTool. Exceptions thrown by `run` become a `failed` envelope, so the
 * model always sees the same shape.
 */
export function defineTool<TParameters extends TSchema>(spec: EzcToolSpec<TParameters>): EzcTool {
	const tool: EzcTool = {
		name: spec.name,
		label: spec.label ?? spec.name,
		description: spec.description,
		parameters: spec.parameters,
		level: spec.level,
		replay: spec.replay,
		async execute(_toolCallId, params, signal) {
			try {
				return toToolResult(await spec.run(params as Static<TParameters>, signal));
			} catch (error) {
				const message = error instanceof Error ? error.message : String(error);
				return toToolResult({ outcome: "failed", data: { error: message }, hint: "Check the arguments or ask the user." });
			}
		},
	};
	return tool;
}
