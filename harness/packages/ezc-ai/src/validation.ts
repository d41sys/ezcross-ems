/**
 * Tool-argument validation with LLM quirk coercion.
 *
 * Design adapted from oh-my-pi (omp) packages/ai validateToolArguments — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import { Kind, type TSchema, TypeGuard } from "@sinclair/typebox";
import { Value } from "@sinclair/typebox/value";
import type { Tool, ToolCall } from "./types.ts";

function isTypeBoxSchema(schema: unknown): schema is TSchema {
	return TypeGuard.IsSchema(schema as TSchema);
}

function schemaProperties(schema: TSchema): Record<string, TSchema> | undefined {
	const props = (schema as { properties?: Record<string, TSchema> }).properties;
	return props;
}

function requiredKeys(schema: TSchema): string[] {
	const required = (schema as { required?: string[] }).required;
	return Array.isArray(required) ? required : [];
}

function coercePrimitive(value: unknown, schema: TSchema): unknown {
	const kind = schema[Kind];
	if (kind === "Number" || kind === "Integer") {
		if (typeof value === "string" && value.trim() !== "" && !Number.isNaN(Number(value))) {
			const n = Number(value);
			if (kind === "Integer") return Math.trunc(n);
			return n;
		}
	}
	if (kind === "Boolean") {
		if (value === "true") return true;
		if (value === "false") return false;
	}
	return value;
}

function coerceObject(args: unknown, schema: TSchema): unknown {
	if (args === null || typeof args !== "object" || Array.isArray(args)) return args;
	const props = schemaProperties(schema);
	if (!props) return args;

	const out: Record<string, unknown> = { ...(args as Record<string, unknown>) };
	const required = new Set(requiredKeys(schema));

	for (const [key, propSchema] of Object.entries(props)) {
		if (!(key in out)) continue;
		const value = out[key];
		// null on optional → omit
		if (value === null && !required.has(key)) {
			delete out[key];
			continue;
		}
		if (value === null && required.has(key)) {
			continue;
		}
		out[key] = coercePrimitive(value, propSchema);
		const nestedProps = schemaProperties(propSchema);
		if (nestedProps && out[key] !== null && typeof out[key] === "object" && !Array.isArray(out[key])) {
			out[key] = coerceObject(out[key], propSchema);
		}
	}
	return out;
}

/**
 * Validate tool call arguments against the tool schema.
 * Applies coercion: `"24"` → `24`, `null` on optional → omitted.
 * @throws Error when validation fails or arguments carry a parse-error sentinel.
 */
export function validateToolArguments(tool: Tool, toolCall: ToolCall): ToolCall["arguments"] {
	const originalArgs = toolCall.arguments;
	if (originalArgs && typeof originalArgs === "object" && "__parseError" in originalArgs) {
		const parseError = (originalArgs as { __parseError?: unknown }).__parseError;
		const rawJson = String((originalArgs as { __rawJson?: unknown }).__rawJson ?? "");
		throw new Error(
			`Validation failed for tool "${toolCall.name}": Tool call arguments are not valid JSON.\nParse Error: ${parseError}\nRaw JSON:\n${rawJson}`,
		);
	}

	const schema = tool.parameters;
	if (!isTypeBoxSchema(schema)) {
		// Plain JSON-schema-ish object: return args as-is after optional null strip.
		if (originalArgs && typeof originalArgs === "object" && !Array.isArray(originalArgs)) {
			const out = { ...(originalArgs as Record<string, unknown>) };
			for (const [k, v] of Object.entries(out)) {
				if (v === null) delete out[k];
			}
			return out;
		}
		return (originalArgs ?? {}) as ToolCall["arguments"];
	}

	let normalized = coerceObject(originalArgs ?? {}, schema);

	if (!Value.Check(schema, normalized)) {
		const errors = [...Value.Errors(schema, normalized)].map((e) => `${e.path}: ${e.message}`);
		throw new Error(
			`Validation failed for tool "${toolCall.name}": ${errors.join("; ") || "arguments do not match schema"}`,
		);
	}

	return normalized as ToolCall["arguments"];
}
