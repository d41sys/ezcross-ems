/**
 * Environment → ServerConfig.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import { homedir } from "node:os";
import { join } from "node:path";
import type { ServerConfig } from "./types.ts";

const DEFAULT_MODEL = "anthropic/claude-sonnet-4-5";
const DEFAULT_PORT = 8787;

export function loadConfig(env: Record<string, string | undefined> = process.env): ServerConfig {
	const port = Number.parseInt(env.EZC_PORT ?? String(DEFAULT_PORT), 10);
	if (!Number.isFinite(port) || port <= 0 || port > 65535) {
		throw new Error(`Invalid EZC_PORT: ${env.EZC_PORT}`);
	}

	const devRedeem = env.EZC_DEV_REDEEM === "1" || env.EZC_DEV_REDEEM === "true";
	const nodeEnv = env.NODE_ENV ?? "development";
	if (devRedeem && nodeEnv === "production") {
		throw new Error("EZC_DEV_REDEEM is not allowed when NODE_ENV=production");
	}

	return {
		port,
		backendUrl: (env.EZC_BACKEND_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, ""),
		serverSecret: env.EZC_SERVER_SECRET ?? "",
		modelRef: env.EZC_MODEL ?? DEFAULT_MODEL,
		devRedeem,
		nodeEnv,
		sessionDir: env.EZC_SESSION_DIR ?? join(homedir(), ".ezcross-agent", "sessions"),
		hostname: env.EZC_HOSTNAME ?? "127.0.0.1",
	};
}

export function parseModelRef(ref: string): { provider: string; modelId: string } {
	const slash = ref.indexOf("/");
	if (slash <= 0 || slash === ref.length - 1) {
		throw new Error(`EZC_MODEL must be provider/modelId, got: ${ref}`);
	}
	return { provider: ref.slice(0, slash), modelId: ref.slice(slash + 1) };
}
