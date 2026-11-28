/**
 * Bun.serve WebSocket host: hello/ticket → session bind → frame dispatch.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import {
	AuthStorage,
	createLocalModel,
	getModel,
	LOCAL_PROVIDER,
	resolveLocalBaseUrl,
	streamSimple,
	type Model,
	type Provider,
	type StreamFn,
} from "@ezcross/ezc-ai";
import { AgentSession } from "@ezcross/ezc-harness";
import {
	WIRE_PROTO,
	WireDecodeError,
	decodeClientFrame,
	encodeFrame,
	type ClientFrame,
	type HostFrame,
} from "@ezcross/ezc-wire";
import { loadConfig, parseModelRef } from "./config.ts";
import { createDefaultSessionFactory } from "./default-session.ts";
import { createRedeemTicket, TicketRedeemError } from "./redeem.ts";
import { SessionHub } from "./session-hub.ts";
import type { RedeemTicket, RunningServer, ServerConfig, SessionFactory } from "./types.ts";
import type { UserSession } from "./user-session.ts";

interface SocketData {
	id: string;
	phase: "hello" | "bound";
	userId?: string;
}

interface Ws {
	send: (data: string | Buffer) => number | void;
	close: (code?: number, reason?: string) => void;
	data: SocketData;
}

function sendFrame(ws: Ws, frame: HostFrame): void {
	try {
		ws.send(encodeFrame(frame));
	} catch {
		// socket already closed
	}
}

function resolveModel(config: ServerConfig): Model {
	if (config.model) return config.model;
	const { provider, modelId } = parseModelRef(config.modelRef);
	// Local servers are not in the static catalog; build the entry from EZC_LOCAL_BASE_URL, as `ezc run` does.
	if (provider === LOCAL_PROVIDER) return createLocalModel(modelId, resolveLocalBaseUrl());
	const model = getModel(provider as Provider, modelId);
	if (!model) {
		throw new Error(`Unknown model ${config.modelRef}`);
	}
	return model;
}

function resolveStreamFn(config: ServerConfig): StreamFn {
	if (config.streamFn) return config.streamFn;
	return (model, context, options) => streamSimple(model, context, options);
}

function buildSessionFactory(config: ServerConfig, auth: AuthStorage): SessionFactory {
	if (config.sessionFactory) return config.sessionFactory;

	const useTestSurface = Boolean(config.tools || config.extensions || config.streamFn || config.model);
	if (useTestSurface) {
		return async ctx => {
			const options = {
				model: ctx.model,
				streamFn: ctx.streamFn,
				tools: config.tools ?? [],
				extensions: config.extensions ?? [],
				approver: ctx.approver,
				asker: ctx.asker,
				getApiKey: (model: Model) => auth.getApiKey(model.provider),
			};
			return ctx.resume
				? AgentSession.resume(ctx.sessionFile, options)
				: AgentSession.create({ ...options, sessionFile: ctx.sessionFile, sessionId: ctx.sessionId });
		};
	}

	return createDefaultSessionFactory({
		backendUrl: config.backendUrl,
		authStorage: auth,
		serverSecret: config.serverSecret,
		fetchImpl: config.fetchImpl,
	});
}

export interface StartServerOptions extends Partial<ServerConfig> {
	config?: Partial<ServerConfig>;
}

/**
 * Start the ezc-server WebSocket host.
 * Injectable redeem + sessionFactory keep unit tests off the network and providers.
 */
export function startServer(options: StartServerOptions = {}): RunningServer {
	const base = loadConfig(process.env);
	const config: ServerConfig = { ...base, ...options, ...options.config };

	if (config.devRedeem && config.nodeEnv === "production") {
		throw new Error("EZC_DEV_REDEEM is not allowed when NODE_ENV=production");
	}

	const auth = new AuthStorage();
	const model = resolveModel(config);
	const streamFn = resolveStreamFn(config);
	const redeem: RedeemTicket =
		config.redeemTicket ??
		createRedeemTicket({
			backendUrl: config.backendUrl,
			serverSecret: config.serverSecret,
			devRedeem: config.devRedeem,
			fetchImpl: config.fetchImpl,
		});

	const hub = new SessionHub({
		sessionDir: config.sessionDir,
		model,
		streamFn,
		sessionFactory: buildSessionFactory(config, auth),
		tools: config.tools,
		extensions: config.extensions,
	});

	let socketSeq = 0;

	const server = Bun.serve<SocketData>({
		port: config.port,
		hostname: config.hostname ?? "0.0.0.0",
		fetch(req, srv) {
			const upgraded = srv.upgrade(req, {
				data: { id: `sock-${++socketSeq}`, phase: "hello" },
			});
			if (upgraded) return undefined as unknown as Response;
			return new Response("ezc-server: WebSocket endpoint. Connect with a WS client.", {
				status: 200,
				headers: { "content-type": "text/plain; charset=utf-8" },
			});
		},
		websocket: {
			open(_ws) {
				// Wait for hello.
			},
			async message(ws, message) {
				const text = typeof message === "string" ? message : new TextDecoder().decode(message as Buffer);
				let frame: ClientFrame;
				try {
					frame = decodeClientFrame(text);
				} catch (error) {
					const detail =
						error instanceof WireDecodeError
							? error.message
							: error instanceof Error
								? error.message
								: String(error);
					const code = error instanceof WireDecodeError ? error.code : "invalid_frame";
					sendFrame(ws as unknown as Ws, { t: "error", message: detail, code });
					return;
				}

				if (ws.data.phase === "hello") {
					await handleHello(ws as unknown as Ws, frame, redeem, hub, model);
					return;
				}

				const userId = ws.data.userId;
				if (!userId) {
					sendFrame(ws as unknown as Ws, { t: "error", message: "Not bound", code: "not_bound" });
					return;
				}
				const userSession = hub.get(userId);
				if (!userSession) {
					sendFrame(ws as unknown as Ws, { t: "error", message: "Session gone", code: "session_gone" });
					return;
				}
				userSession.dispatch(ws.data.id, frame);
			},
			close(ws) {
				const userId = ws.data.userId;
				if (!userId) return;
				hub.get(userId)?.detach(ws.data.id);
			},
		},
	});

	const hostname = config.hostname ?? "0.0.0.0";
	const port = server.port ?? config.port;
	return {
		port,
		hostname,
		url: `ws://${hostname === "0.0.0.0" ? "127.0.0.1" : hostname}:${port}`,
		stop: () => {
			server.stop(true);
		},
		sessionCount: () => hub.sessionCount(),
		connectionCount: userId => hub.connectionCount(userId),
	};
}

async function handleHello(
	ws: Ws,
	frame: ClientFrame,
	redeem: RedeemTicket,
	hub: SessionHub,
	model: Model,
): Promise<void> {
	if (frame.t !== "hello") {
		sendFrame(ws, { t: "error", message: "First frame must be hello", code: "hello_required" });
		return;
	}
	if (frame.proto !== WIRE_PROTO) {
		sendFrame(ws, {
			t: "error",
			message: `Protocol mismatch: client ${frame.proto}, server ${WIRE_PROTO}`,
			code: "proto_mismatch",
		});
		sendFrame(ws, { t: "bye", reason: "proto_mismatch" });
		// Stay open long enough for both frames to flush; client should disconnect.
		return;
	}
	if (!frame.ticket) {
		sendFrame(ws, { t: "error", message: "hello.ticket is required", code: "ticket_missing" });
		return;
	}

	let identity;
	try {
		identity = await redeem(frame.ticket);
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		const code = error instanceof TicketRedeemError ? error.code : "ticket_invalid";
		sendFrame(ws, { t: "error", message, code });
		sendFrame(ws, { t: "bye", reason: "ticket_invalid" });
		setTimeout(() => ws.close(1008, "ticket_invalid"), 0);
		return;
	}

	let userSession: UserSession;
	try {
		userSession = await hub.getOrCreate(identity);
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		sendFrame(ws, { t: "error", message, code: "session_create_failed" });
		ws.close(1011, "session_create_failed");
		return;
	}

	ws.data.phase = "bound";
	ws.data.userId = identity.userId;
	userSession.attach({
		id: ws.data.id,
		send: data => {
			ws.send(data);
		},
	});

	sendFrame(ws, {
		t: "welcome",
		proto: WIRE_PROTO,
		sessionId: userSession.session.sessionId,
		state: {
			...userSession.snapshotState(),
			sessionName: frame.name,
			model: {
				id: model.id,
				name: model.name,
				provider: model.provider,
				contextWindow: model.contextWindow,
			},
		},
	});
	userSession.replay(ws.data.id);
}
