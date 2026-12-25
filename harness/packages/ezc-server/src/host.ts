/**
 * Bun.serve WebSocket host: hello/ticket → session bind → frame dispatch.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import {
	acpAgentFor,
	AuthStorage,
	createLocalModel,
	createAcpModel,
	createAcpProvider,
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
import { ModelCatalog } from "./model-choice.ts";
import { ModelSignIn } from "./model-sign-in.ts";
import { createRedeemTicket, TicketRedeemError } from "./redeem.ts";
import { SessionHub } from "./session-hub.ts";
import type { RedeemTicket, RunningServer, ServerConfig, SessionFactory } from "./types.ts";
import type { UserSession } from "./user-session.ts";

export const DEFAULT_MAX_PAYLOAD_LENGTH = 4 * 1024 * 1024;

/** Hosts only this machine can reach. */
const LOOPBACK = new Set(["127.0.0.1", "localhost", "::1"]);

const textDecoder = new TextDecoder();

type SocketPhase = "hello" | "authenticating" | "bound" | "closed";

interface SocketData {
	id: string;
	phase: SocketPhase;
	userId?: string;
}

type ScheduleClose = (ws: Ws, code: number, reason: string) => void;

/** Read `ws.data.phase` across `await` points where `close(ws)` may mutate it concurrently. */
function isClosed(ws: Ws): boolean {
	return ws.data.phase === "closed";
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
	const agent = acpAgentFor(provider);
	if (agent) return createAcpModel(agent, modelId);
	const model = getModel(provider as Provider, modelId);
	if (!model) {
		throw new Error(`Unknown model ${config.modelRef}`);
	}
	return model;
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

	const maxPayloadLength = config.maxPayloadLength ?? DEFAULT_MAX_PAYLOAD_LENGTH;
	if (!Number.isSafeInteger(maxPayloadLength) || maxPayloadLength <= 0) {
		throw new Error(`Invalid maxPayloadLength: ${String(config.maxPayloadLength)}`);
	}

	const auth = new AuthStorage();
	const model = resolveModel(config);
	const agent = acpAgentFor(model.provider);
	const acp = agent && !config.streamFn ? createAcpProvider(agent, { onAuthRequired: () => signIn?.require() }) : undefined;
	const hostname = config.hostname ?? "127.0.0.1";
	const catalog = acp && agent?.offersModels ? new ModelCatalog(() => acp.listModels(model), () => hub.broadcastState()) : undefined;
	const signIn: ModelSignIn | undefined =
		acp && agent?.signIn && LOOPBACK.has(hostname)
			? new ModelSignIn({
					...agent.signIn,
					signIn: signal => acp.signIn(signal),
					onChange: () => {
						if (signIn?.state) catalog?.clear();
						else void catalog?.load();
						hub.broadcastState();
					},
				})
			: undefined;
	const streamFn: StreamFn = config.streamFn ?? acp?.stream ?? streamSimple;
	const redeem: RedeemTicket =
		config.redeemTicket ??
		createRedeemTicket({
			backendUrl: config.backendUrl,
			serverSecret: config.serverSecret,
			devRedeem: config.devRedeem,
			fetchImpl: config.fetchImpl,
			timeoutMs: config.redeemTimeoutMs,
		});

	const hub = new SessionHub({
		sessionDir: config.sessionDir,
		model,
		streamFn,
		sessionFactory: buildSessionFactory(config, auth),
		tools: config.tools,
		extensions: config.extensions,
		signIn,
		catalog,
	});

	let socketSeq = 0;
	let stopped = false;
	const closeTimers = new Set<ReturnType<typeof setTimeout>>();
	const scheduleClose: ScheduleClose = (ws, code, reason) => {
		if (stopped) return;
		const timer = setTimeout(() => {
			closeTimers.delete(timer);
			try {
				ws.close(code, reason);
			} catch {
				// socket already closed
			}
		}, 0);
		closeTimers.add(timer);
	};

	const server = Bun.serve<SocketData>({
		port: config.port,
		hostname,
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
			maxPayloadLength,
			open(_ws) {
				// Wait for hello.
			},
			async message(ws, message) {
				if (ws.data.phase === "closed" || stopped) return;
				if (ws.data.phase === "authenticating") {
					sendFrame(ws as unknown as Ws, {
						t: "error",
						message: "Handshake already in progress",
						code: "hello_in_progress",
					});
					return;
				}

				const text = typeof message === "string" ? message : textDecoder.decode(message as Buffer);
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
					if (code === "proto_mismatch") {
						sendFrame(ws as unknown as Ws, { t: "bye", reason: "proto_mismatch" });
						ws.data.phase = "closed";
						scheduleClose(ws as unknown as Ws, 1002, "proto_mismatch");
					}
					return;
				}

				if (ws.data.phase === "hello") {
					await handleHello(ws as unknown as Ws, frame, redeem, hub, scheduleClose, () => stopped);
					// Only once somebody is there: it starts the agent.
					if (ws.data.userId && !signIn?.state) void catalog?.load();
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
				ws.data.phase = "closed";
				const userId = ws.data.userId;
				if (!userId) return;
				hub.get(userId)?.detach(ws.data.id);
			},
		},
	});

	const port = server.port ?? config.port;
	return {
		port,
		hostname,
		url: `ws://${hostname === "0.0.0.0" ? "127.0.0.1" : hostname}:${port}`,
		stop: () => {
			stopped = true;
			for (const timer of closeTimers) clearTimeout(timer);
			closeTimers.clear();
			hub.closeAll();
			signIn?.close();
			acp?.close();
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
	scheduleClose: ScheduleClose,
	isStopped: () => boolean,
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
		ws.data.phase = "closed";
		scheduleClose(ws, 1002, "proto_mismatch");
		return;
	}
	if (!frame.ticket || !frame.ticket.trim()) {
		sendFrame(ws, { t: "error", message: "hello.ticket is required", code: "ticket_missing" });
		return;
	}

	ws.data.phase = "authenticating";

	let identity;
	try {
		identity = await redeem(frame.ticket);
	} catch (error) {
		if (isClosed(ws) || isStopped()) return;
		const message = error instanceof Error ? error.message : String(error);
		const code = error instanceof TicketRedeemError ? error.code : "ticket_invalid";
		sendFrame(ws, { t: "error", message, code });
		sendFrame(ws, { t: "bye", reason: "ticket_invalid" });
		ws.data.phase = "closed";
		scheduleClose(ws, 1008, "ticket_invalid");
		return;
	}

	if (isClosed(ws) || isStopped()) return;

	let userSession: UserSession;
	try {
		userSession = await hub.getOrCreate(identity);
	} catch (error) {
		if (isClosed(ws) || isStopped()) return;
		const message = error instanceof Error ? error.message : String(error);
		sendFrame(ws, { t: "error", message, code: "session_create_failed" });
		ws.data.phase = "closed";
		scheduleClose(ws, 1011, "session_create_failed");
		return;
	}

	if (isClosed(ws) || isStopped()) return;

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
		state: { ...userSession.snapshotState(), sessionName: frame.name },
	});
	userSession.replay(ws.data.id);
}
