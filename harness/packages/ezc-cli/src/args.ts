/**
 * Argv parsing for the ezc CLI.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli flag handling — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

/** Flags that never consume the next token as a value. */
export const BOOLEAN_FLAGS: Record<string, true> = {
	yes: true,
	json: true,
	help: true,
	h: true,
	version: true,
	v: true,
};

export interface ParsedArgv {
	command: string | undefined;
	positionals: string[];
	flags: Record<string, string | true>;
}

/**
 * Parse `argv` after the binary name has been stripped.
 * Supports `--flag value`, `--flag=value`, and bare boolean flags.
 */
export function parseArgv(argv: readonly string[]): ParsedArgv {
	const positionals: string[] = [];
	const flags: Record<string, string | true> = {};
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
				flags[body.slice(0, eq)] = body.slice(eq + 1);
				continue;
			}
			if (BOOLEAN_FLAGS[body]) {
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
			if (BOOLEAN_FLAGS[name]) {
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
	const value = flags[name];
	return typeof value === "string" ? value : undefined;
}

export function flagBool(flags: Record<string, string | true>, name: string): boolean {
	return flags[name] === true || flags[name] === "true" || flags[name] === "1";
}

/** Split `provider/id` model refs used by chat/run. */
export function parseModelRef(ref: string): { provider: string; id: string } {
	const slash = ref.indexOf("/");
	if (slash <= 0 || slash === ref.length - 1) {
		throw new Error(`Invalid model ref "${ref}"; expected provider/id (e.g. anthropic/claude-sonnet-4-5)`);
	}
	return { provider: ref.slice(0, slash), id: ref.slice(slash + 1) };
}
