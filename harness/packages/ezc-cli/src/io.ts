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

/** Minimal stream surface needed by `readRawHidden`, testable without a real TTY. */
export interface HiddenInputStream {
	isRaw?: boolean;
	setRawMode(mode: boolean): void;
	resume(): void;
	pause(): void;
	setEncoding(encoding: BufferEncoding): void;
	on(event: "data", listener: (chunk: string | Buffer) => void): unknown;
	on(event: "error", listener: (error: unknown) => void): unknown;
	on(event: "end" | "close", listener: () => void): unknown;
	off(event: "data", listener: (chunk: string | Buffer) => void): unknown;
	off(event: "error", listener: (error: unknown) => void): unknown;
	off(event: "end" | "close", listener: () => void): unknown;
}

function shallowErrorMessage(error: unknown): string {
	if (error instanceof Error) return error.message || error.name || "Error";
	if (typeof error === "string") return error;
	return Object.prototype.toString.call(error);
}

function toJsonSafe(value: unknown, ancestors: Set<object>): unknown {
	if (value === null || typeof value === "boolean" || typeof value === "string") return value;
	if (typeof value === "number") return Number.isFinite(value) ? value : null;
	if (typeof value === "bigint") return value.toString();
	if (typeof value === "undefined" || typeof value === "function" || typeof value === "symbol") return undefined;
	if (typeof value !== "object") return String(value);

	if (ancestors.has(value)) return "[Circular]";
	ancestors.add(value);
	try {
		if (value instanceof Error) {
			return { name: value.name || "Error", message: value.message };
		}
		try {
			const maybeToJson = (value as { toJSON?: unknown }).toJSON;
			if (typeof maybeToJson === "function") {
				const jsonVal = (maybeToJson as () => unknown).call(value);
				if (jsonVal !== value) return toJsonSafe(jsonVal, ancestors);
			}
		} catch (error) {
			return `[Unserializable: ${shallowErrorMessage(error)}]`;
		}
		if (Array.isArray(value)) {
			return value.map(item => {
				const normalized = toJsonSafe(item, ancestors);
				return normalized === undefined ? null : normalized;
			});
		}
		const out: Record<string, unknown> = {};
		for (const key of Object.keys(value)) {
			try {
				const propVal = (value as Record<string, unknown>)[key];
				const normalized = toJsonSafe(propVal, ancestors);
				if (normalized !== undefined) out[key] = normalized;
			} catch (error) {
				out[key] = `[Unreadable: ${shallowErrorMessage(error)}]`;
			}
		}
		return out;
	} finally {
		ancestors.delete(value);
	}
}

/** Cycle-safe, BigInt-safe, throwing-getter-safe JSON serialization that never throws. */
export function safeJsonStringify(value: unknown): string {
	try {
		const normalized = toJsonSafe(value, new Set<object>());
		const serialized = JSON.stringify(normalized);
		return serialized === undefined ? "null" : serialized;
	} catch (error) {
		return JSON.stringify(`[Unserializable: ${shallowErrorMessage(error)}]`);
	}
}

/** Format any thrown value (`Error`, primitive, `Object.create(null)`, cyclic object) without throwing. */
export function formatError(error: unknown): string {
	if (error instanceof Error) {
		return error.message || error.name || "Error";
	}
	if (typeof error === "string") return error;
	if (error === null) return "Unknown error (null)";
	if (error === undefined) return "Unknown error (undefined)";
	if (typeof error === "number" || typeof error === "boolean" || typeof error === "bigint" || typeof error === "symbol") {
		return String(error);
	}
	if (typeof error === "object") {
		try {
			const message = (error as { message?: unknown }).message;
			if (typeof message === "string" && message.length > 0) return message;
		} catch (getterError) {
			return `Unreadable error object (${shallowErrorMessage(getterError)})`;
		}
		return safeJsonStringify(error);
	}
	return Object.prototype.toString.call(error);
}

function isBrokenPipeError(error: unknown): boolean {
	if (!error || typeof error !== "object") return false;
	const code = (error as { code?: unknown }).code;
	return code === "EPIPE" || code === "ERR_STREAM_DESTROYED";
}

function createSafeWriter(stream: NodeJS.WriteStream, fallback?: NodeJS.WriteStream): WriteFn {
	let warned = false;
	return (text: string) => {
		try {
			stream.write(text);
		} catch (error) {
			if (isBrokenPipeError(error)) return;
			if (!warned && fallback && fallback !== stream) {
				warned = true;
				try {
					fallback.write(`[io] stream write error: ${formatError(error)}\n`);
				} catch (fallbackError) {
					if (isBrokenPipeError(fallbackError)) return;
				}
			}
		}
	};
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
	const stderr = options.stderr ?? createSafeWriter(process.stderr);
	const stdout = options.stdout ?? createSafeWriter(process.stdout, process.stderr);

	let lineIter: AsyncIterator<string> | undefined;
	// Bun's console iterator locks stdin on creation, so every read must share one.
	let consoleIter: AsyncIterator<string> | undefined;
	let inputClosed = false;
	if (options.lines) lineIter = iterateLines(options.lines)[Symbol.asyncIterator]();

	async function nextInjected(): Promise<string | null> {
		if (!lineIter || inputClosed) return null;
		try {
			const step = await lineIter.next();
			if (step.done) {
				inputClosed = true;
				return null;
			}
			return String(step.value);
		} catch (error) {
			inputClosed = true;
			stderr(`[io] input stream error: ${formatError(error)}\n`);
			return null;
		}
	}

	/**
	 * One stdin read at a time. A caller that stopped waiting (a question cancelled by Ctrl-C) leaves its read
	 * pending; the next `readLine` joins it, so the line the user types next is not swallowed by the abandoned one.
	 */
	let pendingRead: Promise<string | null> | undefined;

	async function readNext(): Promise<string | null> {
		if (lineIter) return nextInjected();
		if (inputClosed) return null;
		try {
			// Bun exposes console as an async iterable of stdin lines.
			consoleIter ??= (console as unknown as AsyncIterable<string>)[Symbol.asyncIterator]();
			const step = await consoleIter.next();
			if (step.done) {
				inputClosed = true;
				return null;
			}
			return String(step.value);
		} catch (error) {
			inputClosed = true;
			consoleIter = undefined;
			stderr(`[io] stdin read error: ${formatError(error)}\n`);
			return null;
		}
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
			return await readRawHidden(stdin, stdout, stderr);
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

export async function readRawHidden(
	stdin: HiddenInputStream,
	stdout: WriteFn = text => process.stdout.write(text),
	stderr: WriteFn = text => process.stderr.write(text),
): Promise<string> {
	return await new Promise<string>((resolve, reject) => {
		const wasRaw = Boolean(stdin.isRaw);
		let buffer = "";
		let settled = false;
		let cleaned = false;
		let rawEnabled = false;

		const cleanup = () => {
			if (cleaned) return;
			cleaned = true;
			stdin.off("data", onData);
			stdin.off("error", onError);
			stdin.off("end", onEnd);
			stdin.off("close", onEnd);
			if (rawEnabled) {
				try {
					stdin.setRawMode(wasRaw);
				} catch (error) {
					stderr(`[io] failed to restore terminal raw mode: ${formatError(error)}\n`);
				}
			}
			try {
				stdin.pause();
			} catch (error) {
				stderr(`[io] failed to pause stdin: ${formatError(error)}\n`);
			}
		};

		const finishResolve = (value: string) => {
			if (settled) return;
			settled = true;
			cleanup();
			stdout("\n");
			resolve(value);
		};

		const finishReject = (error: Error) => {
			if (settled) return;
			settled = true;
			cleanup();
			reject(error);
		};

		const onEnd = () => {
			finishResolve(buffer);
		};

		const onError = (error: unknown) => {
			const message = formatError(error);
			stderr(`[io] hidden input stream error: ${message}\n`);
			finishReject(error instanceof Error ? error : new Error(message));
		};

		const onData = (chunk: string | Buffer) => {
			const text = typeof chunk === "string" ? chunk : chunk.toString("utf8");
			for (const ch of text) {
				if (ch === "\n" || ch === "\r") {
					finishResolve(buffer);
					return;
				}
				if (ch === "\u0003") {
					finishReject(new Error("Interrupted"));
					return;
				}
				if (ch === "\u0004") {
					finishResolve(buffer);
					return;
				}
				if (ch === "\u007f" || ch === "\b") {
					buffer = buffer.slice(0, -1);
					continue;
				}
				if (ch >= " " || ch === "\t") buffer += ch;
			}
		};

		try {
			stdin.setRawMode(true);
			rawEnabled = true;
			stdin.resume();
			stdin.setEncoding("utf8");
		} catch (error) {
			const message = formatError(error);
			stderr(`[io] failed to enable raw terminal mode: ${message}\n`);
			finishReject(error instanceof Error ? error : new Error(message));
			return;
		}

		stdin.on("data", onData);
		stdin.on("error", onError);
		stdin.on("end", onEnd);
		stdin.on("close", onEnd);
	});
}
