/**
 * Terminal asker for `ask_user`: prints the question, its options as a numbered list
 * and reads one line from stdin.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent tools/ask selector fallback —
 * MIT License Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc. Rewritten for @ezcross/ezc-cli; no omp source
 * copied verbatim. A number picks an option, any other text is a free-text answer,
 * and an empty line asks again. EOF (no more input) or Ctrl-C (the run's abort signal)
 * cancels: there is no default answer, `--yes` included.
 */

import type { Asker, QuestionAnswer, QuestionRequest } from "@ezcross/ezc-harness";
import { formatError, type Io } from "./io.ts";

const ANSWERED_BY = "cli:user";

function formatQuestion(request: QuestionRequest): string {
	const question = typeof request.question === "string" ? request.question : "";
	const lines = [`? ${question}`];
	const confirmIssues = Array.isArray(request.confirmIssues) ? request.confirmIssues : [];
	for (const issue of confirmIssues) lines.push(`  ! ${issue.id}: ${issue.message}`);
	const options = Array.isArray(request.options) ? request.options : [];
	options.forEach((option, index) => {
		const hint = index === request.recommended ? " (recommended)" : "";
		const detail = option.description ? ` - ${option.description}` : "";
		lines.push(`  ${index + 1}) ${option.label}${hint}${detail}`);
	});
	return `${lines.join("\n")}\n`;
}

export function makeAsker(io: Io): Asker {
	return async (request, signal) => {
		if (signal?.aborted) return { cancelled: true };

		const options = Array.isArray(request.options) ? request.options : [];
		io.stdout(formatQuestion(request));
		const prompt = options.length > 0 ? `Number (1-${options.length}) or your own answer: ` : "Your answer: ";

		let settledByAbort = false;
		let onAbort: (() => void) | undefined;
		const cancelled = new Promise<null>(resolve => {
			onAbort = () => {
				settledByAbort = true;
				resolve(null);
			};
			if (signal?.aborted) {
				onAbort();
			} else {
				signal?.addEventListener("abort", onAbort, { once: true });
			}
		});

		try {
			for (;;) {
				if (signal?.aborted) return { cancelled: true };
				const readPromise = io.readLine(prompt);
				// Ensure a rejection on an abandoned read after abort does not become an unhandled rejection.
				readPromise.then(
					() => undefined,
					error => {
						if (settledByAbort) {
							io.stderr(`[asker] abandoned input read failed: ${formatError(error)}\n`);
						}
					},
				);

				let line: string | null;
				try {
					line = await Promise.race([readPromise, cancelled]);
				} catch (error) {
					io.stderr(`[asker] input read error: ${formatError(error)}\n`);
					return { cancelled: true };
				}

				if (line === null || signal?.aborted) return { cancelled: true };
				const text = line.trim();
				if (text.length === 0) continue;
				if (/^\d+$/.test(text)) {
					const choice = Number(text);
					if (Number.isSafeInteger(choice) && choice >= 1 && choice <= options.length) {
						const option = options[choice - 1];
						if (option) return { selected: option.label, answeredBy: ANSWERED_BY } satisfies QuestionAnswer;
					}
					if (options.length > 0) {
						io.stdout(`No option ${text}.\n`);
						continue;
					}
				}
				return { custom: text, answeredBy: ANSWERED_BY } satisfies QuestionAnswer;
			}
		} finally {
			if (onAbort) signal?.removeEventListener("abort", onAbort);
		}
	};
}
