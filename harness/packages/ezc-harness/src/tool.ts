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
import { Value } from "@sinclair/typebox/value";

/** Authority a tool needs. Drives the approval policy (§7.1). */
export type ToolLevel = "read" | "simulate" | "write_task" | "dispatch";
export const TOOL_LEVELS: readonly ToolLevel[] = ["read", "simulate", "write_task", "dispatch"];

/** `safe`: re-running yields an equivalent answer, so stale copies may be evicted. */
export type ToolReplay = "safe" | "never";

/**
 * `not_found`: nothing has the id the call named. `refused`: the request is wrong and must change.
 * `infeasible`: the problem itself has no solution; never use it for a refused request.
 */
export type ToolOutcome = "ok" | "infeasible" | "not_found" | "refused" | "failed" | "not_better_than_baseline" | "blocked";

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
	/** Typed output schema for the tool's structured `data` payload (or `details` for non-envelope tools). */
	outputSchema?: TSchema;
}

export interface ToolOutputValidationResult {
	valid: boolean;
	errors: string[];
}

/** Validate a tool's structured output payload against its declared TypeBox `outputSchema`. */
export function validateToolOutput(schema: TSchema, data: unknown): ToolOutputValidationResult {
	if (Value.Check(schema, data)) return { valid: true, errors: [] };
	const errors = [...Value.Errors(schema, data)].map(err => `${err.path || "/"}: ${err.message}`);
	return { valid: false, errors: errors.length > 0 ? errors : ["output does not match outputSchema"] };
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

export interface EzcToolRunContext {
	toolCallId: string;
}

export interface EzcToolSpec<TParameters extends TSchema, TOutput extends TSchema = TSchema> {
	name: string;
	label?: string;
	description: string;
	parameters: TParameters;
	outputSchema?: TOutput;
	level: ToolLevel;
	replay: ToolReplay;
	run: (params: Static<TParameters>, signal?: AbortSignal, context?: EzcToolRunContext) => Promise<ToolEnvelope>;
}

/**
 * Build an EzcTool. Exceptions thrown by `run` become a `failed` envelope, so the
 * model always sees the same shape. When `outputSchema` is declared, successful
 * payloads are validated before returning to the model.
 */
export function defineTool<TParameters extends TSchema, TOutput extends TSchema = TSchema>(
	spec: EzcToolSpec<TParameters, TOutput>,
): EzcTool {
	const tool: EzcTool = {
		name: spec.name,
		label: spec.label ?? spec.name,
		description: spec.description,
		parameters: spec.parameters,
		...(spec.outputSchema !== undefined ? { outputSchema: spec.outputSchema } : {}),
		level: spec.level,
		replay: spec.replay,
		async execute(toolCallId, params, signal) {
			try {
				const envelope = await spec.run(params as Static<TParameters>, signal, { toolCallId });
				if (spec.outputSchema !== undefined && (envelope.outcome === "ok" || envelope.outcome === "not_better_than_baseline")) {
					const check = validateToolOutput(spec.outputSchema, envelope.data);
					if (!check.valid) {
						return toToolResult({
							outcome: "failed",
							data: { error: `Output validation failed for ${spec.name}: ${check.errors.join("; ")}` },
							hint: "The tool returned an unexpected output shape; do not guess missing values.",
						});
					}
				}
				return toToolResult(envelope);
			} catch (error) {
				const message = error instanceof Error ? error.message : String(error);
				return toToolResult({ outcome: "failed", data: { error: message }, hint: "Check the arguments or ask the user." });
			}
		},
	};
	return tool;
}
