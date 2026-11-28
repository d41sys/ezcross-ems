/**
 * @ezcross/ezc-server — WebSocket host for ezcross-ems agent sessions.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

export { startServer, type StartServerOptions } from "./host.ts";
export { loadConfig, parseModelRef } from "./config.ts";
export { createRedeemTicket, TicketRedeemError } from "./redeem.ts";
export { createDefaultSessionFactory } from "./default-session.ts";
export { SessionHub } from "./session-hub.ts";
export { UserSession } from "./user-session.ts";
export { sessionEventToHostFrames } from "./session-events.ts";
export type {
	RedeemedIdentity,
	RedeemTicket,
	RunningServer,
	ServerConfig,
	SessionFactory,
	SessionFactoryContext,
} from "./types.ts";
