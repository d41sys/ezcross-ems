/**
 * Host config and ticket identity types for ezc-server.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import type { Model, StreamFn } from "@ezcross/ezc-ai";
import type { AgentSession, Approver, Asker, ExtensionFactory, EzcTool } from "@ezcross/ezc-harness";

/** Identity returned after a WebSocket ticket is redeemed. */
export interface RedeemedIdentity {
	userId: string;
	email: string;
	token: string;
}

/** Redeem a single-use ticket into a backend user identity + JWT. */
export type RedeemTicket = (ticket: string) => Promise<RedeemedIdentity>;

export interface SessionFactoryContext {
	identity: RedeemedIdentity;
	model: Model;
	streamFn: StreamFn;
	/** JSONL log to open: `resume` true → it exists and is reopened, false → create it. */
	sessionFile: string;
	/** Session id for a created log (`<userId>-<uuid>`); a resumed log keeps its own header id. */
	sessionId: string;
	resume: boolean;
	/** Host-provided approver that bridges WS approve/deny. */
	approver: Approver;
	/** Host-provided asker that bridges `ask_user` to WS question-request / answer. */
	asker: Asker;
}

export type SessionFactory = (ctx: SessionFactoryContext) => Promise<AgentSession>;

export interface ServerConfig {
	port: number;
	backendUrl: string;
	serverSecret: string;
	/** `provider/modelId`, default `codex/default`; `codex`, `claude-code` and `omp` are agents on this machine, reached over ACP. */
	modelRef: string;
	/** Accept ticket `dev` as a local smoke identity. */
	devRedeem: boolean;
	/** Refuse to boot when true and `devRedeem` is on. */
	nodeEnv: string;
	sessionDir: string;
	redeemTicket?: RedeemTicket;
	sessionFactory?: SessionFactory;
	/** Override model + stream (tests inject a scripted stream). */
	model?: Model;
	streamFn?: StreamFn;
	/** Extra tools (tests); production uses forecast tools from the factory. */
	tools?: EzcTool[];
	extensions?: ExtensionFactory[];
	hostname?: string;
	fetchImpl?: typeof fetch;
	/** Maximum incoming WebSocket message size in bytes (default 4 MiB). */
	maxPayloadLength?: number;
	/** Timeout for backend ticket redemption requests in milliseconds (default 10 s). */
	redeemTimeoutMs?: number;
}

export interface RunningServer {
	port: number;
	hostname: string;
	url: string;
	stop: () => void;
	/** Test/ops: how many live user sessions are held. */
	sessionCount: () => number;
	/** Test/ops: sockets currently attached to a user. */
	connectionCount: (userId: string) => number;
}
