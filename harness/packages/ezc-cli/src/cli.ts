/**
 * CLI entry: parse argv, dispatch commands, return exit codes.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli.ts command
 * dispatch — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

import { AuthStorage, type AuthStorageOptions, type FetchLike, type StreamFn } from "@ezcross/ezc-ai";
import type { ApprovalRequest, Approver } from "@ezcross/ezc-harness";
import { flagBool, flagString, parseArgv } from "./args.ts";
import { makeAsker } from "./asker.ts";
import { DEFAULT_BACKEND_URL } from "./backend-auth.ts";
import { isSubcommand, rootHelp } from "./cli-commands.ts";
import { runEvalCommand } from "./eval-cmd.ts";
import { runInteractiveMode } from "./interactive-mode.ts";
import { createIo, type Io, type IoOptions } from "./io.ts";
import { runLoginCommand, runLogoutCommand } from "./login.ts";
import { resolveModelOrExit, runModelsCommand } from "./models-cmd.ts";
import { runPrintMode } from "./print-mode.ts";
import { createCliSession } from "./session-factory.ts";

export interface CliDeps {
	/** Override process.env for auth + backend token resolution. */
	env?: Record<string, string | undefined>;
	auth?: AuthStorage;
	authOptions?: AuthStorageOptions;
	/** Replaces the provider stream (tests); `ezc eval` hands the model to it, so one function can play several. */
	streamFn?: StreamFn;
	fetch?: FetchLike;
	io?: IoOptions;
	/** When set, used instead of process exit side effects (tests). */
	argv?: string[];
}

function buildAuth(deps: CliDeps): AuthStorage {
	if (deps.auth) return deps.auth;
	return new AuthStorage({
		...deps.authOptions,
		env: deps.env ?? deps.authOptions?.env ?? process.env,
	});
}

function buildIo(deps: CliDeps): Io {
	return deps.io ? createIo(deps.io) : createIo();
}

function makeApprover(yes: boolean, io: Io): Approver {
	return async (request: ApprovalRequest) => {
		if (yes) return { approved: true, approver: "cli:yes" };
		const label = `${request.toolName} (${request.level})`;
		const ok = await io.confirm(`Approve ${label}? [y/N] `);
		return { approved: ok, approver: "cli:user", reason: ok ? undefined : "denied by user" };
	};
}

async function runChatOrPrint(
	kind: "chat" | "run",
	flags: Record<string, string | true>,
	deps: CliDeps,
	auth: AuthStorage,
	io: Io,
): Promise<number> {
	const modelRef = flagString(flags, "model");
	if (!modelRef) {
		io.stderr(`Missing --model <provider/id>\n`);
		return 1;
	}
	const resolved = await resolveModelOrExit(modelRef, auth, io, { env: deps.env, fetch: deps.fetch });
	if ("exitCode" in resolved) return resolved.exitCode;

	const yes = flagBool(flags, "yes");
	const backendUrl = flagString(flags, "backend") ?? DEFAULT_BACKEND_URL;
	const sessionFile = flagString(flags, "session");
	const traceFile = flagString(flags, "trace");
	const json = flagBool(flags, "json");

	if (kind === "run") {
		const prompt = flagString(flags, "prompt");
		if (!prompt) {
			io.stderr(`Missing --prompt <text>\n`);
			return 1;
		}
		try {
			const session = await createCliSession({
				model: resolved.model,
				apiKey: resolved.apiKey,
				streamFn: deps.streamFn,
				sessionFile,
				resumeSession: Boolean(sessionFile),
				backendUrl,
				env: deps.env ?? process.env,
				fetch: deps.fetch,
				approver: makeApprover(yes, io),
				asker: makeAsker(io),
				traceFile,
			});
			return await runPrintMode({ session, prompt, io, json, traceFile });
		} catch (error) {
			io.stderr(`${error instanceof Error ? error.message : String(error)}\n`);
			return 1;
		}
	}

	try {
		const session = await createCliSession({
			model: resolved.model,
			apiKey: resolved.apiKey,
			streamFn: deps.streamFn,
			sessionFile,
			resumeSession: Boolean(sessionFile),
			backendUrl,
			env: deps.env ?? process.env,
			fetch: deps.fetch,
			approver: makeApprover(yes, io),
			asker: makeAsker(io),
			traceFile,
		});
		return await runInteractiveMode({ session, io, traceFile });
	} catch (error) {
		io.stderr(`${error instanceof Error ? error.message : String(error)}\n`);
		return 1;
	}
}

/**
 * Run the CLI against `argv` (already without node/bun + script path).
 * Returns a process exit code; does not call `process.exit`.
 */
export async function runCli(argv: readonly string[], deps: CliDeps = {}): Promise<number> {
	const parsed = parseArgv(argv);
	const io = buildIo(deps);
	const auth = buildAuth(deps);

	if (!parsed.command || flagBool(parsed.flags, "help") || flagBool(parsed.flags, "h")) {
		if (parsed.command && isSubcommand(parsed.command) && (flagBool(parsed.flags, "help") || flagBool(parsed.flags, "h"))) {
			const { COMMANDS } = await import("./cli-commands.ts");
			const help = COMMANDS.find(c => c.name === parsed.command);
			if (help) {
				io.stdout(`${help.usage}\n\n${help.summary}\n`);
				return 0;
			}
		}
		if (!parsed.command) {
			io.stdout(`${rootHelp()}\n`);
			return 0;
		}
	}

	if (flagBool(parsed.flags, "version") || flagBool(parsed.flags, "v")) {
		io.stdout("ezc 0.1.0\n");
		return 0;
	}

	if (!isSubcommand(parsed.command)) {
		io.stderr(`Unknown command "${parsed.command}".\n\n${rootHelp()}\n`);
		return 1;
	}

	switch (parsed.command) {
		case "login": {
			const provider = parsed.positionals[0];
			if (!provider) {
				io.stderr("Usage: ezc login <provider> [--api-key <key>]\n");
				return 1;
			}
			return runLoginCommand({
				provider,
				apiKey: flagString(parsed.flags, "api-key"),
				auth,
				io,
			});
		}
		case "logout": {
			const provider = parsed.positionals[0];
			if (!provider) {
				io.stderr("Usage: ezc logout <provider>\n");
				return 1;
			}
			return runLogoutCommand({ provider, auth, io });
		}
		case "models": {
			return runModelsCommand({
				provider: parsed.positionals[0],
				auth,
				io,
				env: deps.env,
				fetch: deps.fetch,
			});
		}
		case "eval":
			return runEvalCommand({
				models: parsed.positionals,
				flags: parsed.flags,
				auth,
				io,
				env: deps.env,
				fetch: deps.fetch,
				streamFn: deps.streamFn,
			});
		case "chat":
			return runChatOrPrint("chat", parsed.flags, deps, auth, io);
		case "run":
			return runChatOrPrint("run", parsed.flags, deps, auth, io);
		default:
			io.stderr(`Unknown command "${parsed.command}"\n`);
			return 1;
	}
}
