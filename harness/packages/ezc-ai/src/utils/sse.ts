/**
 * Minimal server-sent-events reader over a fetch `Response` body.
 *
 * Design adapted from oh-my-pi (omp) packages/ai SSE handling — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

export interface ServerSentEvent {
	event: string;
	data: string;
	/** Set on a frame the stream ended in the middle of (no terminating blank line). */
	trailing?: true;
}

function parseFrame(frame: string): ServerSentEvent | undefined {
	let event = "message";
	const data: string[] = [];
	for (const line of frame.split("\n")) {
		if (line === "" || line.startsWith(":")) continue;
		const colon = line.indexOf(":");
		const field = colon === -1 ? line : line.slice(0, colon);
		const rest = colon === -1 ? "" : line.slice(colon + 1);
		const value = rest.startsWith(" ") ? rest.slice(1) : rest;
		if (field === "event") event = value;
		else if (field === "data") data.push(value);
	}
	return data.length === 0 ? undefined : { event, data: data.join("\n") };
}

/** Yield SSE frames as they complete; chunk boundaries may fall anywhere. */
export async function* readServerSentEvents(
	body: ReadableStream<Uint8Array>,
	signal?: AbortSignal,
): AsyncGenerator<ServerSentEvent> {
	const decoder = new TextDecoder();
	const reader = body.getReader();
	const onAbort = () => {
		void reader.cancel(signal?.reason).catch(() => undefined);
	};
	if (signal?.aborted) {
		await reader.cancel(signal.reason).catch(() => undefined);
		reader.releaseLock();
		throw signal.reason ?? new Error("Request was aborted");
	}
	signal?.addEventListener("abort", onAbort, { once: true });
	let buffer = "";
	try {
		while (true) {
			if (signal?.aborted) throw signal.reason ?? new Error("Request was aborted");
			const chunk = await reader.read();
			if (signal?.aborted) throw signal.reason ?? new Error("Request was aborted");
			const done = chunk.done;
			buffer += done ? decoder.decode() : decoder.decode(chunk.value, { stream: true });
			// Defer a trailing '\r' until the next chunk so a split '\r\n' never becomes '\n\n'.
			let trailingCR = false;
			if (!done && buffer.endsWith("\r")) {
				buffer = buffer.slice(0, -1);
				trailingCR = true;
			}
			buffer = buffer.replace(/\r\n?/g, "\n");
			let boundary = buffer.indexOf("\n\n");
			while (boundary !== -1) {
				const parsed = parseFrame(buffer.slice(0, boundary));
				buffer = buffer.slice(boundary + 2);
				if (parsed) yield parsed;
				boundary = buffer.indexOf("\n\n");
			}
			if (trailingCR) buffer += "\r";
			if (done) break;
		}
		const tail = parseFrame(buffer);
		if (tail) yield { ...tail, trailing: true };
	} finally {
		signal?.removeEventListener("abort", onAbort);
		reader.releaseLock();
	}
}
