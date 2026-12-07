/**
 * Print mode: single-shot `ezc run` (text or JSON transcript).
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/print-mode — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

import type { AgentSession, SessionStopReason } from "@ezcross/ezc-harness";
import { formatError, type Io, safeJsonStringify } from "./io.ts";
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
		try {
			renderer.handle(event);
		} catch (error) {
			options.io.stderr(`[print-mode] render error: ${formatError(error)}\n`);
		}
	});

	const onSigInt = () => {
		options.io.stderr("\n^C aborting run\n");
		try {
			options.session.abort();
		} catch (error) {
			options.io.stderr(`[print-mode] abort error: ${formatError(error)}\n`);
		}
	};
	process.on("SIGINT", onSigInt);

	let outcome: SessionStopReason = "error";
	let promptFailed = false;
	let closeFailed = false;
	try {
		outcome = await options.session.prompt(options.prompt);
	} catch (error) {
		promptFailed = true;
		options.io.stderr(`${formatError(error)}\n`);
	} finally {
		process.off("SIGINT", onSigInt);
		try {
			await options.session.close();
		} catch (closeError) {
			closeFailed = true;
			options.io.stderr(`[print-mode] failed to close session: ${formatError(closeError)}\n`);
		} finally {
			try {
				unsubscribe();
			} catch (unsubError) {
				options.io.stderr(`[print-mode] unsubscribe error: ${formatError(unsubError)}\n`);
			}
		}
	}

	if (promptFailed) return 1;

	const messages = Array.isArray(options.session.messages) ? options.session.messages : [];
	if (options.json) {
		options.io.stdout(
			`${safeJsonStringify({
				type: "transcript",
				outcome,
				messages,
			})}\n`,
		);
	} else if (!renderer.lastAssistantText()) {
		// Renderer already printed streaming/non-streaming text when present.
		const last = [...messages].reverse().find(m => m && m.role === "assistant");
		if (last && last.role === "assistant" && Array.isArray(last.content)) {
			const blocks: readonly unknown[] = last.content;
			const text = blocks
				.filter(
					(b): b is { type: "text"; text: string } =>
						b !== null &&
						typeof b === "object" &&
						(b as { type?: unknown }).type === "text" &&
						typeof (b as { text?: unknown }).text === "string",
				)
				.map(b => b.text)
				.join("");
			if (text) options.io.stdout(`${text}\n`);
		}
	}

	return closeFailed || Object.hasOwn(FAIL_REASONS, outcome) ? 1 : 0;
}
