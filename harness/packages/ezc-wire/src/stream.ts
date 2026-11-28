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

/** Encode one frame as a single NDJSON line (JSON + trailing newline). */
export function encodeNdjsonLine(frame: WireFrame): string {
	return `${encodeFrame(frame)}\n`;
}

/**
 * Incremental NDJSON parser. Chunks may split mid-line; the trailing partial
 * line is retained until the next push (or flush).
 *
 * Empty lines are skipped. Complete lines that are not valid JSON yield
 * {@link WireDecodeError} with code `invalid_json` when using the throwing
 * push helpers; use {@link NdjsonDecoder.pushRaw} for tolerant raw JSON parse.
 */
export class NdjsonDecoder {
	#carry = "";

	/** Bytes/text still waiting for a terminating newline. */
	get carry(): string {
		return this.#carry;
	}

	/** Reset carry buffer. */
	reset(): void {
		this.#carry = "";
	}

	/**
	 * Push a text chunk; returns complete JSON values (not yet frame-validated).
	 * Invalid complete lines throw {@link WireDecodeError}.
	 */
	pushRaw(chunk: string): unknown[] {
		const combined = this.#carry + chunk;
		const lines = combined.split("\n");
		this.#carry = lines.pop() ?? "";
		const items: unknown[] = [];
		for (const line of lines) {
			const trimmed = line.trim();
			if (!trimmed) continue;
			try {
				items.push(JSON.parse(trimmed) as unknown);
			} catch (err) {
				throw new WireDecodeError("invalid_json", "invalid NDJSON line", err);
			}
		}
		return items;
	}

	/** Push chunk and decode each complete line as any {@link WireFrame}. */
	push(chunk: string): WireFrame[] {
		return this.pushRaw(chunk).map((item) => decodeFrame(item));
	}

	/** Push chunk and decode each complete line as a {@link HostFrame}. */
	pushHost(chunk: string): HostFrame[] {
		return this.pushRaw(chunk).map((item) => decodeHostFrame(item));
	}

	/** Push chunk and decode each complete line as a {@link ClientFrame}. */
	pushClient(chunk: string): ClientFrame[] {
		return this.pushRaw(chunk).map((item) => decodeClientFrame(item));
	}

	/**
	 * Non-throwing push: each complete line becomes a {@link DecodeResult}.
	 * Invalid JSON lines are returned as failed results; carry still advances.
	 */
	tryPush(chunk: string): DecodeResult<WireFrame>[] {
		const combined = this.#carry + chunk;
		const lines = combined.split("\n");
		this.#carry = lines.pop() ?? "";
		const results: DecodeResult<WireFrame>[] = [];
		for (const line of lines) {
			const trimmed = line.trim();
			if (!trimmed) continue;
			try {
				const value = JSON.parse(trimmed) as unknown;
				results.push(tryDecodeFrame(value));
			} catch (err) {
				results.push({
					ok: false,
					error: new WireDecodeError("invalid_json", "invalid NDJSON line", err),
				});
			}
		}
		return results;
	}

	tryPushHost(chunk: string): DecodeResult<HostFrame>[] {
		return this.tryPush(chunk).map((r) => {
			if (!r.ok) return r;
			return tryDecodeHostFrame(r.frame);
		});
	}

	tryPushClient(chunk: string): DecodeResult<ClientFrame>[] {
		return this.tryPush(chunk).map((r) => {
			if (!r.ok) return r;
			return tryDecodeClientFrame(r.frame);
		});
	}

	/**
	 * If carry holds a complete JSON value with no trailing newline (EOF),
	 * parse and clear it. Returns null when carry is empty or incomplete JSON.
	 */
	flushRaw(): unknown | null {
		const trimmed = this.#carry.trim();
		this.#carry = "";
		if (!trimmed) return null;
		try {
			return JSON.parse(trimmed) as unknown;
		} catch (err) {
			throw new WireDecodeError("invalid_json", "invalid NDJSON trailing payload", err);
		}
	}

	flush(): WireFrame | null {
		const value = this.flushRaw();
		return value === null ? null : decodeFrame(value);
	}
}

/**
 * Split a full NDJSON buffer into frames in one shot (no carry).
 * Useful for tests and offline replay.
 */
export function decodeNdjsonBuffer(text: string, direction: "any" | "host" | "client" = "any"): WireFrame[] {
	const decoder = new NdjsonDecoder();
	const frames =
		direction === "host"
			? decoder.pushHost(text)
			: direction === "client"
				? decoder.pushClient(text)
				: decoder.push(text);
	const trailing = text.endsWith("\n") ? null : decoder.flush();
	if (trailing) frames.push(trailing);
	else decoder.reset();
	return frames;
}
