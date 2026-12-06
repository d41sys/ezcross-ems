/**
 * Top-level CLI command table and help text.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli-commands — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim. Subset of
 * commands (login/logout/models/chat/run/eval); no TUI launch path.
 */

export interface CommandHelp {
	name: string;
	summary: string;
	usage: string;
}

export const COMMANDS: readonly CommandHelp[] = Object.freeze(
	[
		{
			name: "login",
			summary: "Store a provider API key (Keychain on macOS, auth.json elsewhere)",
			usage: "ezc login <provider> [--api-key <key>]",
		},
		{
			name: "logout",
			summary: "Remove a stored provider API key",
			usage: "ezc logout <provider>",
		},
		{
			name: "models",
			summary: "List catalog models and whether a key is resolvable",
			usage: "ezc models [provider]",
		},
		{
			name: "chat",
			summary: "Interactive forecasting agent (line loop, no TUI)",
			usage:
				"ezc chat --model <provider/id> [--session file.jsonl] [--trace file.jsonl] [--yes] [--backend URL]",
		},
		{
			name: "run",
			summary: "Single-shot prompt; prints the answer (or JSON with --json)",
			usage:
				"ezc run --model <provider/id> --prompt <text> [--yes] [--json] [--session file.jsonl] [--trace file.jsonl] [--backend URL]",
		},
		{
			name: "eval",
			summary: "Run the forecasting eval set against fixture backends; writes report.md. Exit 1: a gated (anthropic) model made up a number; 2: a model could not be resolved",
			usage:
				"ezc eval <provider/id>... [--set file.jsonl] [--case id,id] [--out dir] [--claim-mode warn|block] [--case-timeout seconds] [--json]",
		},
	].map(cmd => Object.freeze(cmd)),
);

export const COMMAND_NAMES: Record<string, true> = Object.freeze(
	Object.assign(
		Object.create(null) as Record<string, true>,
		Object.fromEntries(COMMANDS.map(c => [c.name, true as const])),
	),
);

export function isSubcommand(name: string | undefined): boolean {
	return typeof name === "string" && Object.hasOwn(COMMAND_NAMES, name) && COMMAND_NAMES[name] === true;
}

export function getCommandHelp(name: string | undefined): CommandHelp | undefined {
	if (!isSubcommand(name)) return undefined;
	return COMMANDS.find(c => c.name === name);
}

export function rootHelp(): string {
	const lines = [
		"ezc — ezcross-ems agent CLI",
		"",
		"Usage:",
		"  ezc <command> [options]",
		"",
		"Commands:",
	];
	for (const cmd of COMMANDS) {
		lines.push(`  ${cmd.name.padEnd(10)} ${cmd.summary}`);
	}
	lines.push("", "Run `ezc <command> --help` for command flags.");
	return lines.join("\n");
}
