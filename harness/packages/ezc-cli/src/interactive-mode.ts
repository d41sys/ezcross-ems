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
import type { Io } from "./io.ts";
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
 * Ctrl-C while idle exits.
 */
export async function runInteractiveMode(options: InteractiveModeOptions): Promise<number> {
	const { session, io } = options;
	const renderer = createSessionRenderer({
		stdout: io.stdout,
		stderr: io.stderr,
		traceFile: options.traceFile,
	});
	const unsubscribe = session.subscribe(event => {
		renderer.handle(event);
	});

	let busy = false;
	let exitRequested = false;
	let sigintCount = 0;

	const onSigInt = () => {
		sigintCount += 1;
		if (busy) {
			io.stderr("\n^C aborting run (Ctrl-C again to exit)\n");
			session.abort();
			return;
		}
		if (sigintCount >= 2) {
			exitRequested = true;
			io.stderr("\n");
			return;
		}
		io.stderr("\n^C (Ctrl-C again to exit, or type /quit)\n");
	};
	process.on("SIGINT", onSigInt);

	io.stdout(`ezc chat — model ${session.model.provider}/${session.model.id} — /quit to exit\n`);

	try {
		if (options.initialPrompt?.trim()) {
			busy = true;
			sigintCount = 0;
			try {
				await session.prompt(options.initialPrompt.trim());
			} finally {
				busy = false;
			}
		}

		while (!exitRequested) {
			const line = await io.readLine("> ");
			if (line === null) break;
			const text = line.trim();
			if (!text) continue;
			if (text === "/quit" || text === "/exit") break;

			busy = true;
			sigintCount = 0;
			try {
				await session.prompt(text);
			} catch (error) {
				io.stderr(`${error instanceof Error ? error.message : String(error)}\n`);
			} finally {
				busy = false;
			}
			if (exitRequested) break;
		}
	} finally {
		process.off("SIGINT", onSigInt);
		await session.close();
		unsubscribe();
	}

	return 0;
}
