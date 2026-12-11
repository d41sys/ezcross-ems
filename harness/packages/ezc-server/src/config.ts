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
const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

function parsePort(raw: string | undefined): number {
	if (raw === undefined || raw === "") return DEFAULT_PORT;
	if (!/^\d+$/.test(raw)) {
		throw new Error(`Invalid EZC_PORT: ${raw} (must be an integer between 0 and 65535)`);
	}
	const port = Number(raw);
	if (!Number.isSafeInteger(port) || port < 0 || port > 65535) {
		throw new Error(`Invalid EZC_PORT: ${raw} (must be an integer between 0 and 65535)`);
	}
	return port;
}

function parseBackendUrl(raw: string | undefined): string {
	if (raw === undefined || raw === "") return DEFAULT_BACKEND_URL;
	if (raw !== raw.trim()) {
		throw new Error(`Invalid EZC_BACKEND_URL: ${raw}`);
	}
	let parsed: URL;
	try {
		parsed = new URL(raw);
	} catch {
		throw new Error(`Invalid EZC_BACKEND_URL: ${raw}`);
	}
	if ((parsed.protocol !== "http:" && parsed.protocol !== "https:") || !parsed.hostname) {
		throw new Error(`Invalid EZC_BACKEND_URL: ${raw} (must use http: or https:)`);
	}
	return raw.replace(/\/+$/, "");
}

export function loadConfig(env: Record<string, string | undefined> = process.env): ServerConfig {
	const port = parsePort(env.EZC_PORT);
	const backendUrl = parseBackendUrl(env.EZC_BACKEND_URL);

	const devRedeem = env.EZC_DEV_REDEEM === "1" || env.EZC_DEV_REDEEM === "true";
	const nodeEnv = env.NODE_ENV ?? "development";
	if (devRedeem && nodeEnv === "production") {
		throw new Error("EZC_DEV_REDEEM is not allowed when NODE_ENV=production");
	}

	const modelRef = env.EZC_MODEL ?? DEFAULT_MODEL;
	parseModelRef(modelRef);

	return {
		port,
		backendUrl,
		serverSecret: env.EZC_SERVER_SECRET ?? "",
		modelRef,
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
	const provider = ref.slice(0, slash);
	const modelId = ref.slice(slash + 1);
	if (!provider.trim() || provider !== provider.trim() || !modelId.trim() || modelId !== modelId.trim()) {
		throw new Error(`EZC_MODEL must be provider/modelId without empty or whitespace-padded segments, got: ${ref}`);
	}
	return { provider, modelId };
}
