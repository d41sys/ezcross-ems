/**
 * Print mode: single-shot `ezc run` (text or JSON transcript).
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/print-mode — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

import type { AgentSession, SessionStopReason } from "@ezcross/ezc-harness";
import type { Io } from "./io.ts";
import { createSessionRenderer } from "./render.ts";

export interface PrintModeOptions {
	session: AgentSession;
	prompt: string;
	io: Io;
	json?: boolean;
	traceFile?: string;
}

const FAIL_REASONS: Record<string, true> = {
	error: true,
	aborted: true,
};

/** Run one prompt and print the final answer (or JSON events). Exit 0/1 by outcome. */
export async function runPrintMode(options: PrintModeOptions): Promise<number> {
	const renderer = createSessionRenderer({
		stdout: options.io.stdout,
		stderr: options.io.stderr,
		json: options.json,
		traceFile: options.traceFile,
	});
	const unsubscribe = options.session.subscribe(event => {
		renderer.handle(event);
	});

	let outcome: SessionStopReason;
	try {
		outcome = await options.session.prompt(options.prompt);
	} finally {
		await options.session.close();
		unsubscribe();
	}

	if (options.json) {
		options.io.stdout(
			`${JSON.stringify({
				type: "transcript",
				outcome,
				messages: options.session.messages,
			})}\n`,
		);
	} else if (!renderer.lastAssistantText()) {
		// Renderer already printed streaming/non-streaming text when present.
		const last = [...options.session.messages].reverse().find(m => m.role === "assistant");
		if (last && last.role === "assistant") {
			const text = last.content
				.filter(b => b.type === "text")
				.map(b => b.text)
				.join("");
			if (text) options.io.stdout(`${text}\n`);
		}
	}

	return FAIL_REASONS[outcome] ? 1 : 0;
}
