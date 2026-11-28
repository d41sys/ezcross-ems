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
import type { Io } from "./io.ts";

const ANSWERED_BY = "cli:user";

function formatQuestion(request: QuestionRequest): string {
	const lines = [`? ${request.question}`];
	for (const issue of request.confirmIssues ?? []) lines.push(`  ! ${issue.id}: ${issue.message}`);
	request.options.forEach((option, index) => {
		const hint = index === request.recommended ? " (recommended)" : "";
		const detail = option.description ? ` - ${option.description}` : "";
		lines.push(`  ${index + 1}) ${option.label}${hint}${detail}`);
	});
	return `${lines.join("\n")}\n`;
}

export function makeAsker(io: Io): Asker {
	return async (request, signal) => {
		io.stdout(formatQuestion(request));
		const prompt = request.options.length > 0 ? `Number (1-${request.options.length}) or your own answer: ` : "Your answer: ";
		const cancelled = new Promise<null>(resolve => {
			if (signal?.aborted) resolve(null);
			signal?.addEventListener("abort", () => resolve(null), { once: true });
		});
		for (;;) {
			const line = await Promise.race([io.readLine(prompt), cancelled]);
			if (line === null) return { cancelled: true };
			const text = line.trim();
			if (text.length === 0) continue;
			if (/^\d+$/.test(text)) {
				const option = request.options[Number(text) - 1];
				if (option) return { selected: option.label, answeredBy: ANSWERED_BY } satisfies QuestionAnswer;
				if (request.options.length > 0) {
					io.stdout(`No option ${text}.\n`);
					continue;
				}
			}
			return { custom: text, answeredBy: ANSWERED_BY } satisfies QuestionAnswer;
		}
	};
}
