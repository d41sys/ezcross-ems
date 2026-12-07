/**
 * Interactive line-loop chat (no TUI). Supports `/quit` only.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/interactive-mode
 * loop/approval parts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim. Bun stdin
 * lines instead of a TUI; only `/quit` slash command.
 */

import type { AgentSession } from "@ezcross/ezc-harness";
import { formatError, type Io } from "./io.ts";
import { createSessionRenderer } from "./render.ts";

export interface InteractiveModeOptions {
	session: AgentSession;
	io: Io;
	traceFile?: string;
	/** Optional first prompt (rarely used; chat is usually empty). */
	initialPrompt?: string;
}

/**
 * Read lines until EOF or `/quit`. Ctrl-C aborts the active run; a second
 * Ctrl-C exits.
 */
export async function runInteractiveMode(options: InteractiveModeOptions): Promise<number> {
	const { session, io } = options;
	const renderer = createSessionRenderer({
		stdout: io.stdout,
		stderr: io.stderr,
		traceFile: options.traceFile,
	});
	const unsubscribe = session.subscribe(event => {
		try {
			renderer.handle(event);
		} catch (error) {
			io.stderr(`[chat] render error: ${formatError(error)}\n`);
		}
	});

	let busy = false;
	let exitRequested = false;
	let sigintCount = 0;

	let resolveExit: (() => void) | undefined;
	const exitWait = new Promise<null>(resolve => {
		resolveExit = () => resolve(null);
	});

	const safeAbort = () => {
		try {
			session.abort();
		} catch (error) {
			io.stderr(`[chat] abort error: ${formatError(error)}\n`);
		}
	};

	const onSigInt = () => {
		sigintCount += 1;
		if (busy) {
			if (sigintCount >= 2) {
				exitRequested = true;
				resolveExit?.();
				io.stderr("\n^C exiting...\n");
				safeAbort();
				return;
			}
			io.stderr("\n^C aborting run (Ctrl-C again to exit)\n");
			safeAbort();
			return;
		}
		if (sigintCount >= 2) {
			exitRequested = true;
			resolveExit?.();
			io.stderr("\n");
			return;
		}
		io.stderr("\n^C (Ctrl-C again to exit, or type /quit)\n");
	};
	process.on("SIGINT", onSigInt);

	const provider = session.model?.provider ?? "unknown";
	const modelId = session.model?.id ?? "unknown";
	io.stdout(`ezc chat — model ${provider}/${modelId} — /quit to exit\n`);

	try {
		if (options.initialPrompt?.trim()) {
			busy = true;
			sigintCount = 0;
			try {
				await session.prompt(options.initialPrompt.trim());
			} catch (error) {
				io.stderr(`${formatError(error)}\n`);
			} finally {
				busy = false;
			}
		}

		while (!exitRequested) {
			const readPromise = io.readLine("> ");
			readPromise.then(
				() => undefined,
				error => {
					if (exitRequested) {
						io.stderr(`[chat] abandoned input read failed: ${formatError(error)}\n`);
					}
				},
			);

			let line: string | null;
			try {
				line = await Promise.race([readPromise, exitWait]);
			} catch (error) {
				io.stderr(`[chat] input error: ${formatError(error)}\n`);
				break;
			}
			if (line === null || exitRequested) break;
			const text = line.trim();
			if (!text) continue;
			if (text === "/quit" || text === "/exit") break;

			busy = true;
			sigintCount = 0;
			try {
				await session.prompt(text);
			} catch (error) {
				io.stderr(`${formatError(error)}\n`);
			} finally {
				busy = false;
			}
			if (exitRequested) break;
		}
	} finally {
		process.off("SIGINT", onSigInt);
		try {
			await session.close();
		} catch (closeError) {
			io.stderr(`[chat] failed to close session: ${formatError(closeError)}\n`);
		} finally {
			try {
				unsubscribe();
			} catch (unsubError) {
				io.stderr(`[chat] unsubscribe error: ${formatError(unsubError)}\n`);
			}
		}
	}

	return 0;
}
