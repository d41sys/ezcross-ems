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

const FORBIDDEN_ARG_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function isPlainRecord(value: unknown): value is Record<string, unknown> {
	return value !== null && typeof value === "object" && !Array.isArray(value);
}

function sanitizeRecord(input: Record<string, unknown>): Record<string, unknown> {
	const out: Record<string, unknown> = {};
	for (const [k, v] of Object.entries(input)) {
		if (FORBIDDEN_ARG_KEYS.has(k)) continue;
		out[k] = sanitizeArgs(v);
	}
	return out;
}

function sanitizeArgs(value: unknown): unknown {
	if (Array.isArray(value)) return value.map(sanitizeArgs);
	if (!isPlainRecord(value)) return value;
	return sanitizeRecord(value);
}

function coercePrimitive(value: unknown, schema: TSchema): unknown {
	const kind = schema[Kind];
	if (kind === "Number" || kind === "Integer") {
		if (typeof value === "string" && value.trim() !== "") {
			const n = Number(value);
			if (Number.isFinite(n)) {
				if (kind === "Integer") return Number.isInteger(n) ? n : value;
				return n;
			}
		}
	}
	if (kind === "Boolean") {
		if (value === "true") return true;
		if (value === "false") return false;
	}
	return value;
}

function coerceObject(args: Record<string, unknown>, schema: TSchema): Record<string, unknown> {
	const props = schemaProperties(schema);
	const out: Record<string, unknown> = { ...args };
	if (!props) return out;

	const required = new Set(requiredKeys(schema));

	for (const [key, propSchema] of Object.entries(props)) {
		if (FORBIDDEN_ARG_KEYS.has(key) || !Object.hasOwn(out, key)) continue;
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
		if (nestedProps && isPlainRecord(out[key])) {
			out[key] = coerceObject(out[key], propSchema);
		}
	}
	return out;
}

function toNullProto(value: unknown): unknown {
	if (Array.isArray(value)) return value.map(toNullProto);
	if (!isPlainRecord(value)) return value;
	const out = Object.create(null) as Record<string, unknown>;
	for (const [k, v] of Object.entries(value)) {
		if (FORBIDDEN_ARG_KEYS.has(k)) continue;
		out[k] = toNullProto(v);
	}
	return out;
}

/**
 * Validate tool call arguments against the tool schema.
 * Applies coercion: `"24"` → `24`, `null` on optional → omitted.
 * @throws Error when validation fails, arguments are non-object, or carry a parse-error sentinel.
 */
export function validateToolArguments(tool: Tool, toolCall: ToolCall): ToolCall["arguments"] {
	const originalArgs: unknown = toolCall.arguments;
	if (isPlainRecord(originalArgs) && Object.hasOwn(originalArgs, "__parseError")) {
		const parseError = originalArgs.__parseError;
		const rawJson = String(originalArgs.__rawJson ?? "");
		throw new Error(
			`Validation failed for tool "${toolCall.name}": Tool call arguments are not valid JSON.\nParse Error: ${parseError}\nRaw JSON:\n${rawJson}`,
		);
	}

	if (originalArgs !== undefined && !isPlainRecord(originalArgs)) {
		throw new Error(
			`Validation failed for tool "${toolCall.name}": Tool call arguments must be a JSON object.`,
		);
	}

	const sanitized = sanitizeRecord(originalArgs ?? {});
	const schema = tool.parameters;
	if (!isTypeBoxSchema(schema)) {
		// Plain JSON-schema-ish object: return sanitized copy after optional null strip.
		for (const [k, v] of Object.entries(sanitized)) {
			if (v === null) delete sanitized[k];
		}
		return sanitized;
	}

	const normalized = coerceObject(sanitized, schema);
	// Check against a null-prototype tree so Object.prototype keys (e.g. toString) never leak into schema checks.
	const checkTarget = toNullProto(normalized);

	if (!Value.Check(schema, checkTarget)) {
		const errors = [...Value.Errors(schema, checkTarget)].map((e) => `${e.path}: ${e.message}`);
		throw new Error(
			`Validation failed for tool "${toolCall.name}": ${errors.join("; ") || "arguments do not match schema"}`,
		);
	}

	return normalized;
}
