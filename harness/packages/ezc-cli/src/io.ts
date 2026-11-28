/**
 * Terminal IO helpers (line input, hidden prompts, y/N confirm).
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes interactive loop
 * conventions — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim. No TUI.
 */

export type WriteFn = (text: string) => void;

export interface Io {
	stdout: WriteFn;
	stderr: WriteFn;
	/** Read one line (no trailing newline). */
	readLine(prompt?: string): Promise<string | null>;
	/** Read a secret with echo disabled when a TTY is available. */
	readHidden(prompt: string): Promise<string>;
	/** Ask `[y/N]`; empty / anything other than y/yes is no. */
	confirm(prompt: string): Promise<boolean>;
}

export interface IoOptions {
	stdout?: WriteFn;
	stderr?: WriteFn;
	/** Injected lines for tests (consumed in order; then EOF). */
	lines?: string[] | AsyncIterable<string>;
	readHidden?: (prompt: string) => Promise<string>;
	confirm?: (prompt: string) => Promise<boolean>;
}

async function* iterateLines(source: string[] | AsyncIterable<string>): AsyncGenerator<string> {
	if (Array.isArray(source)) {
		for (const line of source) yield line;
		return;
	}
	for await (const line of source) yield line;
}

/** Build IO bound to process streams, with optional test injection. */
export function createIo(options: IoOptions = {}): Io {
	const stdout = options.stdout ?? ((text: string) => process.stdout.write(text));
	const stderr = options.stderr ?? ((text: string) => process.stderr.write(text));

	let lineIter: AsyncIterator<string> | undefined;
	// Bun's console iterator locks stdin on creation, so every read must share one.
	let consoleIter: AsyncIterator<string> | undefined;
	if (options.lines) lineIter = iterateLines(options.lines)[Symbol.asyncIterator]();

	async function nextInjected(): Promise<string | null> {
		if (!lineIter) return null;
		const step = await lineIter.next();
		return step.done ? null : step.value;
	}

	/**
	 * One stdin read at a time. A caller that stopped waiting (a question cancelled by Ctrl-C) leaves its read
	 * pending; the next `readLine` joins it, so the line the user types next is not swallowed by the abandoned one.
	 */
	let pendingRead: Promise<string | null> | undefined;

	async function readNext(): Promise<string | null> {
		if (lineIter) return nextInjected();
		// Bun exposes console as an async iterable of stdin lines.
		consoleIter ??= (console as unknown as AsyncIterable<string>)[Symbol.asyncIterator]();
		const step = await consoleIter.next();
		return step.done ? null : String(step.value);
	}

	function readLine(prompt?: string): Promise<string | null> {
		if (prompt) stdout(prompt);
		pendingRead ??= readNext().finally(() => {
			pendingRead = undefined;
		});
		return pendingRead;
	}

	async function readHiddenDefault(prompt: string): Promise<string> {
		if (lineIter) {
			stdout(prompt);
			return (await nextInjected()) ?? "";
		}
		stdout(prompt);
		const stdin = process.stdin;
		if (stdin.isTTY && typeof stdin.setRawMode === "function") {
			return await readRawHidden(stdin);
		}
		const line = await readLine();
		return line ?? "";
	}

	async function confirmDefault(prompt: string): Promise<boolean> {
		const answer = (await readLine(prompt))?.trim().toLowerCase() ?? "";
		return answer === "y" || answer === "yes";
	}

	return {
		stdout,
		stderr,
		readLine,
		readHidden: options.readHidden ?? readHiddenDefault,
		confirm: options.confirm ?? confirmDefault,
	};
}

async function readRawHidden(stdin: NodeJS.ReadStream): Promise<string> {
	return await new Promise<string>((resolve, reject) => {
		const wasRaw = stdin.isRaw;
		stdin.setRawMode(true);
		stdin.resume();
		stdin.setEncoding("utf8");
		let buffer = "";
		const onData = (chunk: string | Buffer) => {
			const text = typeof chunk === "string" ? chunk : chunk.toString("utf8");
			for (const ch of text) {
				if (ch === "\n" || ch === "\r") {
					cleanup();
					process.stdout.write("\n");
					resolve(buffer);
					return;
				}
				if (ch === "\u0003") {
					cleanup();
					reject(new Error("Interrupted"));
					return;
				}
				if (ch === "\u007f" || ch === "\b") {
					buffer = buffer.slice(0, -1);
					continue;
				}
				if (ch >= " " || ch === "\t") buffer += ch;
			}
		};
		const cleanup = () => {
			stdin.off("data", onData);
			stdin.setRawMode(wasRaw);
			stdin.pause();
		};
		stdin.on("data", onData);
	});
}
