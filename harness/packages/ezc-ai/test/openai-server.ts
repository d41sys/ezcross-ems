/**
 * Loopback OpenAI-compatible server for adapter tests: answers POST /v1/chat/completions
 * from a script of replies and GET /v1/models from a fixed body. Real sockets, no fetch mocks.
 */

import { chunkedBody } from "./helpers.ts";

const FIXTURES = new URL("./fixtures/openai-chat/", import.meta.url);

export async function openaiFixture(name: string): Promise<string> {
	return Bun.file(new URL(name, FIXTURES)).text();
}

export interface SeenRequest {
	method: string;
	path: string;
	headers: Record<string, string>;
	body: Record<string, any>;
}

export type Reply = (request: SeenRequest) => Response | Promise<Response>;

export function sseReply(text: string): Reply {
	return () =>
		new Response(chunkedBody(text, 41), { status: 200, headers: { "content-type": "text/event-stream" } });
}

export function errorReply(status: number, message: string, headers: Record<string, string> = {}): Reply {
	return () => Response.json({ error: { message, type: "server_error", code: null } }, { status, headers });
}

export interface StallingReply {
	reply: Reply;
	/** Resolves once the client has dropped the connection. */
	disconnected: Promise<void>;
}

/** Streams `head`, then stalls until the client disconnects. */
export function stallingReply(head: string): StallingReply {
	const { promise: disconnected, resolve } = Promise.withResolvers<void>();
	const reply: Reply = () => {
		const bytes = new TextEncoder().encode(head);
		return new Response(
			new ReadableStream<Uint8Array>({
				start(controller) {
					controller.enqueue(bytes);
				},
				cancel() {
					resolve();
				},
			}),
			{ status: 200, headers: { "content-type": "text/event-stream" } },
		);
	};
	return { reply, disconnected };
}

export interface OpenAIServerOptions {
	/** Replies for successive chat requests; a missing reply answers 500 "script exhausted". */
	replies?: Reply[];
	models?: Reply;
}

export interface FakeOpenAIServer {
	/** Includes the `/v1` suffix, like a model's `baseUrl`. */
	baseUrl: string;
	requests: SeenRequest[];
	chatRequests(): SeenRequest[];
	stop(): void;
}

export function startOpenAIServer(options: OpenAIServerOptions = {}): FakeOpenAIServer {
	const requests: SeenRequest[] = [];
	const replies = options.replies ?? [];
	let chatCalls = 0;
	// Bind loopback explicitly. A wildcard bind lets the kernel hand out an ephemeral port that another
	// app already holds on 127.0.0.1:<port>; connections to 127.0.0.1 then reach that app, not this server.
	const server = Bun.serve({
		hostname: "127.0.0.1",
		port: 0,
		async fetch(request) {
			const path = new URL(request.url).pathname;
			const headers: Record<string, string> = {};
			request.headers.forEach((value, key) => {
				headers[key] = value;
			});
			const raw = request.method === "POST" ? await request.text() : "";
			const seen: SeenRequest = { method: request.method, path, headers, body: raw ? JSON.parse(raw) : {} };
			requests.push(seen);
			if (path === "/v1/models" && options.models) return options.models(seen);
			if (path === "/v1/chat/completions") {
				const reply = replies[chatCalls++];
				return reply ? reply(seen) : new Response("script exhausted", { status: 500 });
			}
			return new Response("not found", { status: 404 });
		},
	});
	return {
		baseUrl: `http://127.0.0.1:${server.port}/v1`,
		requests,
		chatRequests: () => requests.filter((entry) => entry.path === "/v1/chat/completions"),
		stop: () => server.stop(true),
	};
}
