/**
 * Newline-delimited JSON framing for ezc-wire transports.
 *
 * Design adapted from oh-my-pi collab-web JSONL chunking and coding-agent RPC
 * line framing conventions — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-wire; no omp source copied verbatim.
 *
 * omp packages/wire/src/stream.ts is Twitch-style screen share (not NDJSON).
 * EMS places NDJSON helpers here so WebSocket/stdio hosts share one codec.
 */

import {
	decodeClientFrame,
	decodeFrame,
	decodeHostFrame,
	encodeFrame,
	type DecodeResult,
	tryDecodeClientFrame,
	tryDecodeFrame,
	tryDecodeHostFrame,
	WireDecodeError,
} from "./codec.ts";
import type { ClientFrame, HostFrame, WireFrame } from "./types.ts";

export const DEFAULT_MAX_CARRY_BYTES = 4 * 1024 * 1024;

export interface NdjsonDecoderOptions {
	/** Maximum UTF-8 byte length of a single buffered/incoming NDJSON line. Defaults to 4 MiB. */
	maxCarryBytes?: number;
}

const utf8Encoder = new TextEncoder();

function utf8ByteLength(text: string): number {
	if (text.length === 0) return 0;
	if (typeof Buffer !== "undefined") {
		return Buffer.byteLength(text, "utf8");
	}
	return utf8Encoder.encode(text).byteLength;
}

/** Encode one frame as a single NDJSON line (JSON + trailing newline). */
export function encodeNdjsonLine(frame: WireFrame): string {
	const json = encodeFrame(frame);
	if (json.includes("\n") || json.includes("\r")) {
		throw new WireDecodeError("malformed", "encoded NDJSON frame contains unescaped line break");
	}
	return `${json}\n`;
}

/**
 * Incremental NDJSON parser. Chunks may split mid-line; the trailing partial
 * line is retained until the next push (or flush), bounded by `maxCarryBytes`.
 *
 * Empty lines and `\r\n` line endings are handled cleanly. Complete lines that
 * are not valid JSON yield {@link WireDecodeError} with code `invalid_json`
 * when using the throwing push helpers; use {@link NdjsonDecoder.pushRaw} for
 * raw JSON parse or {@link NdjsonDecoder.tryPush} for non-throwing results.
 */
export class NdjsonDecoder {
	#carry = "";
	#carryBytes = 0;
	#discarding = false;
	readonly #maxCarryBytes: number;

	constructor(options: NdjsonDecoderOptions = {}) {
		const max = options.maxCarryBytes ?? DEFAULT_MAX_CARRY_BYTES;
		if (typeof max !== "number" || !Number.isSafeInteger(max) || max <= 0) {
			throw new RangeError(`maxCarryBytes must be a positive safe integer, got ${String(max)}`);
		}
		this.#maxCarryBytes = max;
	}

	/** Bytes/text still waiting for a terminating newline. */
	get carry(): string {
		return this.#carry;
	}

	/** Configured maximum UTF-8 byte length for a single NDJSON line. */
	get maxCarryBytes(): number {
		return this.#maxCarryBytes;
	}

	/** Reset carry buffer and discard state. */
	reset(): void {
		this.#carry = "";
		this.#carryBytes = 0;
		this.#discarding = false;
	}

	#overflowError(): WireDecodeError {
		return new WireDecodeError(
			"malformed",
			`NDJSON line exceeds maxCarryBytes (${this.#maxCarryBytes})`,
		);
	}

	#pushWith<T>(chunk: string, decode: (value: unknown) => T): T[] {
		const items: T[] = [];
		let start = 0;

		while (start < chunk.length) {
			if (this.#discarding) {
				const nl = chunk.indexOf("\n", start);
				if (nl === -1) {
					return items;
				}
				start = nl + 1;
				this.#discarding = false;
				continue;
			}

			const nl = chunk.indexOf("\n", start);
			if (nl === -1) {
				const rest = start === 0 ? chunk : chunk.slice(start);
				const restBytes = utf8ByteLength(rest);
				if (this.#carryBytes + restBytes > this.#maxCarryBytes) {
					this.#carry = "";
					this.#carryBytes = 0;
					this.#discarding = true;
					throw this.#overflowError();
				}
				this.#carry += rest;
				this.#carryBytes += restBytes;
				break;
			}

			const piece = chunk.slice(start, nl);
			start = nl + 1;

			const hasTrailingCr = piece.length > 0 ? piece.endsWith("\r") : this.#carry.endsWith("\r");
			const lineBytes = this.#carryBytes + utf8ByteLength(piece) - (hasTrailingCr ? 1 : 0);
			if (lineBytes > this.#maxCarryBytes) {
				this.reset();
				throw this.#overflowError();
			}

			const rawLine = this.#carry + piece;
			this.reset();

			const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
			const trimmed = line.trim();
			if (!trimmed) continue;

			let parsed: unknown;
			try {
				parsed = JSON.parse(trimmed) as unknown;
			} catch (err) {
				throw new WireDecodeError("invalid_json", "invalid NDJSON line", err);
			}
			items.push(decode(parsed));
		}

		return items;
	}

	#tryPushWith<T>(chunk: string, decode: (value: unknown) => DecodeResult<T>): DecodeResult<T>[] {
		const results: DecodeResult<T>[] = [];
		let start = 0;

		while (start < chunk.length) {
			if (this.#discarding) {
				const nl = chunk.indexOf("\n", start);
				if (nl === -1) {
					return results;
				}
				start = nl + 1;
				this.#discarding = false;
				continue;
			}

			const nl = chunk.indexOf("\n", start);
			if (nl === -1) {
				const rest = start === 0 ? chunk : chunk.slice(start);
				const restBytes = utf8ByteLength(rest);
				if (this.#carryBytes + restBytes > this.#maxCarryBytes) {
					this.#carry = "";
					this.#carryBytes = 0;
					this.#discarding = true;
					results.push({ ok: false, error: this.#overflowError() });
					break;
				}
				this.#carry += rest;
				this.#carryBytes += restBytes;
				break;
			}

			const piece = chunk.slice(start, nl);
			start = nl + 1;

			const hasTrailingCr = piece.length > 0 ? piece.endsWith("\r") : this.#carry.endsWith("\r");
			const lineBytes = this.#carryBytes + utf8ByteLength(piece) - (hasTrailingCr ? 1 : 0);
			if (lineBytes > this.#maxCarryBytes) {
				this.reset();
				results.push({ ok: false, error: this.#overflowError() });
				continue;
			}

			const rawLine = this.#carry + piece;
			this.reset();

			const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
			const trimmed = line.trim();
			if (!trimmed) continue;

			try {
				const parsed = JSON.parse(trimmed) as unknown;
				results.push(decode(parsed));
			} catch (err) {
				results.push({
					ok: false,
					error: new WireDecodeError("invalid_json", "invalid NDJSON line", err),
				});
			}
		}

		return results;
	}

	/**
	 * Push a text chunk; returns complete JSON values (not yet frame-validated).
	 * Invalid complete lines or lines exceeding `maxCarryBytes` throw {@link WireDecodeError}
	 * and leave `carry` cleared; unterminated oversized lines discard subsequent input until `\n`.
	 */
	pushRaw(chunk: string): unknown[] {
		return this.#pushWith(chunk, (value) => value);
	}

	/** Push chunk and decode each complete line as any {@link WireFrame}. */
	push(chunk: string): WireFrame[] {
		return this.#pushWith(chunk, decodeFrame);
	}

	/** Push chunk and decode each complete line as a {@link HostFrame}. */
	pushHost(chunk: string): HostFrame[] {
		return this.#pushWith(chunk, decodeHostFrame);
	}

	/** Push chunk and decode each complete line as a {@link ClientFrame}. */
	pushClient(chunk: string): ClientFrame[] {
		return this.#pushWith(chunk, decodeClientFrame);
	}

	/**
	 * Non-throwing push: each complete line becomes a {@link DecodeResult}.
	 * Invalid JSON lines and oversized lines are returned as failed results; unterminated
	 * oversized lines discard subsequent input until `\n`.
	 */
	tryPush(chunk: string): DecodeResult<WireFrame>[] {
		return this.#tryPushWith(chunk, tryDecodeFrame);
	}

	tryPushHost(chunk: string): DecodeResult<HostFrame>[] {
		return this.#tryPushWith(chunk, tryDecodeHostFrame);
	}

	tryPushClient(chunk: string): DecodeResult<ClientFrame>[] {
		return this.#tryPushWith(chunk, tryDecodeClientFrame);
	}

	#flushRawEntry(): { hasValue: false } | { hasValue: true; value: unknown } {
		if (this.#discarding) {
			this.reset();
			return { hasValue: false };
		}
		const raw = this.#carry;
		this.reset();
		const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
		const trimmed = line.trim();
		if (!trimmed) return { hasValue: false };
		try {
			return { hasValue: true, value: JSON.parse(trimmed) as unknown };
		} catch (err) {
			throw new WireDecodeError("invalid_json", "invalid NDJSON trailing payload", err);
		}
	}

	#tryFlushWith<T>(decode: (value: unknown) => DecodeResult<T>): DecodeResult<T> | null {
		let entry: { hasValue: false } | { hasValue: true; value: unknown };
		try {
			entry = this.#flushRawEntry();
		} catch (err) {
			return {
				ok: false,
				error:
					err instanceof WireDecodeError
						? err
						: new WireDecodeError("malformed", err instanceof Error ? err.message : String(err), err),
			};
		}
		if (!entry.hasValue) return null;
		return decode(entry.value);
	}

	/**
	 * If carry holds a complete JSON value with no trailing newline (EOF),
	 * parse and clear it. Returns null when carry is empty.
	 */
	flushRaw(): unknown | null {
		const entry = this.#flushRawEntry();
		return entry.hasValue ? entry.value : null;
	}

	flush(): WireFrame | null {
		const entry = this.#flushRawEntry();
		return entry.hasValue ? decodeFrame(entry.value) : null;
	}

	flushHost(): HostFrame | null {
		const entry = this.#flushRawEntry();
		return entry.hasValue ? decodeHostFrame(entry.value) : null;
	}

	flushClient(): ClientFrame | null {
		const entry = this.#flushRawEntry();
		return entry.hasValue ? decodeClientFrame(entry.value) : null;
	}

	tryFlush(): DecodeResult<WireFrame> | null {
		return this.#tryFlushWith(tryDecodeFrame);
	}

	tryFlushHost(): DecodeResult<HostFrame> | null {
		return this.#tryFlushWith(tryDecodeHostFrame);
	}

	tryFlushClient(): DecodeResult<ClientFrame> | null {
		return this.#tryFlushWith(tryDecodeClientFrame);
	}
}

/**
 * Split a full NDJSON buffer into frames in one shot (no carry).
 * Enforces `direction` on every line including a trailing line without `\n`.
 * Useful for tests and offline replay.
 */
export function decodeNdjsonBuffer(text: string, direction: "host", options?: NdjsonDecoderOptions): HostFrame[];
export function decodeNdjsonBuffer(text: string, direction: "client", options?: NdjsonDecoderOptions): ClientFrame[];
export function decodeNdjsonBuffer(
	text: string,
	direction?: "any" | "host" | "client",
	options?: NdjsonDecoderOptions,
): WireFrame[];
export function decodeNdjsonBuffer(
	text: string,
	direction: "any" | "host" | "client" = "any",
	options?: NdjsonDecoderOptions,
): WireFrame[] {
	const decoder = new NdjsonDecoder(options);
	if (direction === "host") {
		const frames = decoder.pushHost(text);
		const trailing = decoder.flushHost();
		if (trailing !== null) frames.push(trailing);
		return frames;
	}
	if (direction === "client") {
		const frames = decoder.pushClient(text);
		const trailing = decoder.flushClient();
		if (trailing !== null) frames.push(trailing);
		return frames;
	}
	const frames = decoder.push(text);
	const trailing = decoder.flush();
	if (trailing !== null) frames.push(trailing);
	return frames;
}
