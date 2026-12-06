/**
 * Build an AgentSession for chat/run with EMS forecast tools and built-ins.
 *
 * Design adapted from oh-my-pi (omp) coding-agent session bootstrap conventions —
 * MIT License Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim. EMS tools +
 * backend JWT instead of coding tools.
 */

import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { homedir } from "node:os";
import type { FetchLike, Model, StreamFn } from "@ezcross/ezc-ai";
import { streamSimple } from "@ezcross/ezc-ai";
import {
	AgentSession,
	ANSWER_GUIDANCE,
	type Approver,
	acknowledgementsExtension,
	approvalExtension,
	ASK_USER_GUIDANCE,
	type Asker,
	type BackendClient,
	budgetExtension,
	type ClaimCheckMode,
	claimCheckExtension,
	createBackendAuditSink,
	createBackendClient,
	CURATED_SESSION_TOOL_LEVELS,
	CURATED_SESSION_TOOL_MANIFEST,
	curatedEmsTools,
	type ExtensionFactory,
	type ForecastToolDeps,
	LEVEL_POLICY,
	loopGuardExtension,
	shortCircuitExtension,
	toolResultEvictionExtension,
	untrustedTextExtension,
} from "@ezcross/ezc-harness";
import { DEFAULT_BACKEND_URL, resolveBackendToken } from "./backend-auth.ts";

export const DEFAULT_SYSTEM_PROMPT = `You are the ezcross-ems forecasting assistant. Use tools for facts; never invent numbers. ${ANSWER_GUIDANCE} ${ASK_USER_GUIDANCE}`;

export interface SessionFactoryOptions {
	model: Model;
	apiKey: string;
	/** Override the provider stream (tests inject a scripted fake). */
	streamFn?: StreamFn;
	sessionFile?: string;
	/** When set, resume if the file already exists. */
	resumeSession?: boolean;
	backendUrl?: string;
	env?: Record<string, string | undefined>;
	fetch?: FetchLike;
	approver: Approver;
	/** Answers `ask_user` questions; without one they resolve as cancelled. */
	asker?: Asker;
	systemPrompt?: string;
	/** Optional JSONL event sink path (`--trace`). */
	traceFile?: string;
	/**
	 * A ready backend client (`ezc eval` passes one over the fixture backend). Skips the token
	 * lookup and `backendUrl`; the provider call keeps its own `fetch`.
	 */
	backend?: BackendClient;
	/** Overrides for the forecast tools (`sleep`, `pollMs`, `now`, ...); `backend` is always the one above. */
	toolDeps?: Partial<Omit<ForecastToolDeps, "backend">>;
	/** Mirror the log to the backend (default true). `ezc eval` turns it off: its backend is a fixture. */
	audit?: boolean;
	/** `warn` is what ships. */
	claimMode?: ClaimCheckMode;
}

/** New session file under `EZC_SESSION_DIR` (same variable as ezc-server), else `~/.ezcross-agent/sessions`. */
export function defaultSessionPath(env: Record<string, string | undefined> = process.env): string {
	const dir = env.EZC_SESSION_DIR || join(homedir(), ".ezcross-agent", "sessions");
	mkdirSync(dir, { recursive: true });
	// Random suffix: two sessions started in the same millisecond must not share a file.
	return join(dir, `session-${Date.now()}-${crypto.randomUUID().slice(0, 8)}.jsonl`);
}

export function builtinExtensions(options: { claimMode?: ClaimCheckMode } = {}): ExtensionFactory[] {
	return [
		// Before approval: the approval card must show the acknowledged ids the run will really use.
		acknowledgementsExtension(),
		approvalExtension(LEVEL_POLICY, CURATED_SESSION_TOOL_LEVELS),
		loopGuardExtension(),
		toolResultEvictionExtension(),
		untrustedTextExtension(),
		claimCheckExtension({ mode: options.claimMode }),
		shortCircuitExtension(),
		budgetExtension({ maxTurns: 40, maxTokens: 400_000 }),
	];
}

async function connectBackend(options: SessionFactoryOptions): Promise<BackendClient> {
	const backendUrl = (options.backendUrl ?? DEFAULT_BACKEND_URL).replace(/\/+$/, "");
	const token = await resolveBackendToken({ backendUrl, env: options.env, fetch: options.fetch });
	return createBackendClient({ baseUrl: backendUrl, token, fetch: options.fetch });
}

/** Create or resume a session wired to the curated EMS toolset and built-in extensions. */
export async function createCliSession(options: SessionFactoryOptions): Promise<AgentSession> {
	const backend = options.backend ?? (await connectBackend(options));
	const tools = curatedEmsTools({ ...options.toolDeps, backend });
	const streamFn: StreamFn =
		options.streamFn ??
		((model, context, streamOptions) =>
			streamSimple(model, context, { ...streamOptions, apiKey: options.apiKey, fetch: options.fetch }));

	const sessionFile = options.sessionFile ?? defaultSessionPath(options.env ?? process.env);
	mkdirSync(dirname(sessionFile), { recursive: true });

	const shared = {
		model: options.model,
		streamFn,
		systemPrompt: options.systemPrompt ?? DEFAULT_SYSTEM_PROMPT,
		tools,
		expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
		extensions: builtinExtensions({ claimMode: options.claimMode }),
		approver: options.approver,
		asker: options.asker,
		auditSink: options.audit === false ? undefined : createBackendAuditSink({ client: backend }),
		getApiKey: async () => options.apiKey,
	};

	if (options.resumeSession && existsSync(sessionFile)) {
		return AgentSession.resume(sessionFile, shared);
	}
	return AgentSession.create({ ...shared, sessionFile });
}
