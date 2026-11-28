import type { FetchLike } from "../src/index.ts";

const FIXTURES = new URL("./fixtures/anthropic/", import.meta.url);

export async function fixture(name: string): Promise<string> {
	return Bun.file(new URL(name, FIXTURES)).text();
}

/** SSE body delivered in fixed-size byte chunks so frames straddle reads. */
export function chunkedBody(text: string, chunkSize = 37, signal?: AbortSignal | null): ReadableStream<Uint8Array> {
	const bytes = new TextEncoder().encode(text);
	let offset = 0;
	return new ReadableStream<Uint8Array>({
		pull(controller) {
			if (signal?.aborted) {
				controller.error(signal.reason);
				return;
			}
			if (offset >= bytes.length) {
				controller.close();
				return;
			}
			controller.enqueue(bytes.slice(offset, offset + chunkSize));
			offset += chunkSize;
		},
	});
}

export function sseResponse(text: string, signal?: AbortSignal | null): Response {
	return new Response(chunkedBody(text, 37, signal), {
		status: 200,
		headers: new Headers({ "content-type": "text/event-stream" }),
	});
}

export function jsonError(status: number, type: string, message: string, headers: Record<string, string> = {}) {
	const payload = { type: "error", error: { type, message } };
	return Response.json(payload, { status, headers });
}

export interface RecordedRequest {
	url: string;
	headers: Record<string, string>;
	body: Record<string, unknown>;
}

/** Fake fetch answering successive calls from `replies`; records each request. */
export function fakeFetch(replies: Array<(init: RequestInit) => Response | Promise<Response>>) {
	const requests: RecordedRequest[] = [];
	const fetchFn: FetchLike = async (url, init) => {
		requests.push({
			url,
			headers: init.headers as Record<string, string>,
			body: JSON.parse(init.body as string) as Record<string, unknown>,
		});
		const reply = replies[requests.length - 1];
		if (!reply) throw new Error(`unexpected request #${requests.length}`);
		return reply(init);
	};
	return { fetchFn, requests };
}
