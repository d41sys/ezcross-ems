/**
 * Argv parsing for the ezc CLI.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli flag handling — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

/** Flags that never consume the next token as a value. */
export const BOOLEAN_FLAGS: Record<string, true> = Object.freeze(
	Object.assign(Object.create(null) as Record<string, true>, {
		yes: true,
		json: true,
		help: true,
		h: true,
		version: true,
		v: true,
	}),
);

const FORBIDDEN_FLAG_NAMES = new Set(["__proto__", "constructor", "prototype"]);
const CONTROL_CHARS_RE = /[\x00-\x1f\x7f-\x9f]/;
const ANSI_AND_CONTROL_RE =
	/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)|\x1b[PX^_][\s\S]*?(?:\x1b\\|$)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|\x9b[0-?]*[ -/]*[@-~]|\x9d[^\x07\x9c]*(?:\x07|\x9c)|[\x00-\x1f\x7f-\x9f]/g;
const STRICT_NUMBER_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;

function sanitizeArgDisplay(value: string): string {
	return value.replace(ANSI_AND_CONTROL_RE, "");
}

function isBooleanFlag(name: string): boolean {
	return Object.hasOwn(BOOLEAN_FLAGS, name) && BOOLEAN_FLAGS[name] === true;
}

function isValidFlagName(name: string): boolean {
	if (!name || name.startsWith("-")) return false;
	if (FORBIDDEN_FLAG_NAMES.has(name)) return false;
	if (/\s/.test(name) || CONTROL_CHARS_RE.test(name)) return false;
	return true;
}

export interface ParsedArgv {
	command: string | undefined;
	positionals: string[];
	flags: Record<string, string | true>;
}

/**
 * Parse `argv` after the binary name has been stripped.
 * Supports `--flag value`, `--flag=value`, bare boolean flags, and `--` end-of-options.
 */
export function parseArgv(argv: readonly string[]): ParsedArgv {
	const positionals: string[] = [];
	const flags: Record<string, string | true> = Object.create(null) as Record<string, string | true>;
	let command: string | undefined;

	for (let i = 0; i < argv.length; i++) {
		const token = argv[i]!;
		if (token === "--") {
			positionals.push(...argv.slice(i + 1));
			break;
		}
		if (token.startsWith("--")) {
			const body = token.slice(2);
			const eq = body.indexOf("=");
			if (eq !== -1) {
				const name = body.slice(0, eq);
				if (isValidFlagName(name)) {
					flags[name] = body.slice(eq + 1);
				}
				continue;
			}
			if (!isValidFlagName(body)) {
				continue;
			}
			if (isBooleanFlag(body)) {
				flags[body] = true;
				continue;
			}
			const next = argv[i + 1];
			if (next !== undefined && !next.startsWith("-")) {
				flags[body] = next;
				i += 1;
			} else {
				flags[body] = true;
			}
			continue;
		}
		if (token.startsWith("-") && token.length === 2) {
			const name = token.slice(1);
			if (!isValidFlagName(name)) {
				continue;
			}
			if (isBooleanFlag(name)) {
				flags[name] = true;
				continue;
			}
			const next = argv[i + 1];
			if (next !== undefined && !next.startsWith("-")) {
				flags[name] = next;
				i += 1;
			} else {
				flags[name] = true;
			}
			continue;
		}
		if (command === undefined) command = token;
		else positionals.push(token);
	}

	return { command, positionals, flags };
}

export function flagString(flags: Record<string, string | true>, name: string): string | undefined {
	if (!Object.hasOwn(flags, name)) return undefined;
	const value = flags[name];
	return typeof value === "string" ? value : undefined;
}

export function flagBool(flags: Record<string, string | true>, name: string): boolean {
	if (!Object.hasOwn(flags, name)) return false;
	const value = flags[name];
	if (value === true) return true;
	if (typeof value !== "string") return false;
	const normalized = value.trim().toLowerCase();
	return normalized === "true" || normalized === "1";
}

export interface FlagNumberOptions {
	min?: number;
	max?: number;
	integer?: boolean;
}

/**
 * Parse a strict finite numeric flag value. Returns `undefined` when the flag is absent.
 * Throws when present without a value, empty/whitespace, non-finite, trailing garbage, or out of bounds.
 */
export function flagNumber(
	flags: Record<string, string | true>,
	name: string,
	options: FlagNumberOptions = {},
): number | undefined {
	if (!Object.hasOwn(flags, name)) return undefined;
	const raw = flags[name];
	if (typeof raw !== "string") {
		throw new Error(`Flag --${name} requires a numeric value`);
	}
	const trimmed = raw.trim();
	if (!STRICT_NUMBER_RE.test(trimmed)) {
		throw new Error(`Flag --${name} must be a finite number, got "${sanitizeArgDisplay(raw)}"`);
	}
	const parsed = Number(trimmed);
	if (!Number.isFinite(parsed)) {
		throw new Error(`Flag --${name} must be a finite number, got "${sanitizeArgDisplay(raw)}"`);
	}
	if (options.integer && !Number.isInteger(parsed)) {
		throw new Error(`Flag --${name} must be an integer, got "${sanitizeArgDisplay(raw)}"`);
	}
	if (options.min !== undefined && parsed < options.min) {
		throw new Error(`Flag --${name} must be >= ${options.min}, got ${parsed}`);
	}
	if (options.max !== undefined && parsed > options.max) {
		throw new Error(`Flag --${name} must be <= ${options.max}, got ${parsed}`);
	}
	return parsed;
}

/** Split `provider/id` model refs used by chat/run. */
export function parseModelRef(ref: string): { provider: string; id: string } {
	if (typeof ref !== "string" || CONTROL_CHARS_RE.test(ref)) {
		throw new Error(
			`Invalid model ref "${sanitizeArgDisplay(String(ref))}"; expected provider/id (e.g. anthropic/claude-sonnet-4-5)`,
		);
	}
	const slash = ref.indexOf("/");
	if (slash <= 0 || slash === ref.length - 1) {
		throw new Error(
			`Invalid model ref "${sanitizeArgDisplay(ref)}"; expected provider/id (e.g. anthropic/claude-sonnet-4-5)`,
		);
	}
	const provider = ref.slice(0, slash);
	const id = ref.slice(slash + 1);
	if (!provider.trim() || /\s/.test(provider) || !id.trim() || id !== id.trim()) {
		throw new Error(
			`Invalid model ref "${sanitizeArgDisplay(ref)}"; expected provider/id (e.g. anthropic/claude-sonnet-4-5)`,
		);
	}
	return { provider, id };
}
