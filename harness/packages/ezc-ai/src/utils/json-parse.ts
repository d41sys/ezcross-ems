/**
 * Best-effort parsing of tool-call argument JSON that may still be streaming.
 *
 * Design adapted from oh-my-pi (omp) packages/utils json-parse.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim. Strategy here:
 * close the open string/containers of a (possibly trimmed) prefix and retry.
 */

/** `text` with its open string and containers closed; a dangling `\` is dropped. */
function closeOpenJson(text: string): string {
	const open: string[] = [];
	let inString = false;
	let escaped = false;
	for (const ch of text) {
		if (inString) {
			if (escaped) escaped = false;
			else if (ch === "\\") escaped = true;
			else if (ch === '"') inString = false;
			continue;
		}
		if (ch === '"') inString = true;
		else if (ch === "{") open.push("}");
		else if (ch === "[") open.push("]");
		else if (ch === "}" || ch === "]") open.pop();
	}
	const body = escaped ? text.slice(0, -1) : text;
	return body + (inString ? '"' : "") + open.reverse().join("");
}

/**
 * Parse possibly-incomplete JSON. Never throws: returns `{}` for empty or
 * unrecoverable input, else the longest prefix that closes into valid JSON.
 */
export function parseStreamingJson<T = Record<string, unknown>>(partial: string | undefined): T {
	const text = partial?.trim() ?? "";
	if (text === "") return {} as T;
	try {
		const value = JSON.parse(text) as unknown;
		if (value !== null && typeof value === "object") return value as T;
		return {} as T;
	} catch {}
	for (let end = text.length; end > 0; end--) {
		// Drop dangling separators/keys so the closed prefix is well-formed.
		const prefix = text.slice(0, end).replace(/[\s,:]+$/, "");
		if (prefix === "") break;
		try {
			const value = JSON.parse(closeOpenJson(prefix)) as unknown;
			if (value !== null && typeof value === "object") return value as T;
		} catch {}
	}
	return {} as T;
}
