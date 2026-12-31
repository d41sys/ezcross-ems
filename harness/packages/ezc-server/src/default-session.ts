/**
 * Production AgentSession factory: forecast tools + approval policy against the EMS backend.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import { AuthStorage, type Model } from "@ezcross/ezc-ai";
import {
	acknowledgementsExtension,
	AgentSession,
	approvalExtension,
	ANSWER_GUIDANCE,
	ASK_USER_GUIDANCE,
	type BackendClientOptions,
	budgetExtension,
	claimCheckExtension,
	createBackendAuditSink,
	createBackendClient,
	CURATED_SESSION_TOOL_LEVELS,
	CURATED_SESSION_TOOL_MANIFEST,
	curatedEmsTools,
	LEVEL_POLICY,
	loopGuardExtension,
	shortCircuitExtension,
	toolResultEvictionExtension,
	untrustedTextExtension,
} from "@ezcross/ezc-harness";
// Written by the frontend from its component library (`answer-ui-prompt.test.ts`); do not edit by hand.
import answerUiGuidance from "./answer-ui.md" with { type: "text" };
import { DEV_TOKEN } from "./redeem.ts";
import type { SessionFactory, SessionFactoryContext } from "./types.ts";

export interface DefaultSessionFactoryOptions {
	backendUrl: string;
	authStorage?: AuthStorage;
	/** Sent with audit appends so the backend records `origin: server`. */
	serverSecret?: string;
	fetchImpl?: BackendClientOptions["fetch"];
}

export function createDefaultSessionFactory(options: DefaultSessionFactoryOptions): SessionFactory {
	const backendRoot = options.backendUrl.replace(/\/+$/, "");
	const apiBase = backendRoot.endsWith("/api/v1") ? backendRoot : `${backendRoot}/api/v1`;
	const auth = options.authStorage ?? new AuthStorage();

	return async (ctx: SessionFactoryContext) => {
		// Read per request: the hub swaps `identity.token` when the user reconnects with a fresh ticket.
		const backend = createBackendClient({
			baseUrl: apiBase,
			token: () => ctx.identity.token,
			serverSecret: options.serverSecret,
			fetch: options.fetchImpl,
		});
		const tools = curatedEmsTools({ backend });
		const sessionOptions = {
			model: ctx.model,
			streamFn: ctx.streamFn,
			systemPrompt: [
				"You are the ezcross-ems agent for energy forecasts and optimisation experiments.",
				"Use tools for all numbers. Never invent measurements or metrics.",
				ANSWER_GUIDANCE,
				ASK_USER_GUIDANCE,
				answerUiGuidance,
				`Authenticated user: ${ctx.identity.email}.`,
			],
			tools,
			expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
			extensions: [
				// Before approval: the approval card must show the acknowledged ids the run will really use.
				acknowledgementsExtension(),
				approvalExtension(LEVEL_POLICY, CURATED_SESSION_TOOL_LEVELS),
				loopGuardExtension(),
				budgetExtension({ maxTurns: 40, maxTokens: 2_000_000 }),
				toolResultEvictionExtension(),
				untrustedTextExtension(),
				claimCheckExtension(),
				shortCircuitExtension(),
			],
			approver: ctx.approver,
			asker: ctx.asker,
			getApiKey: (model: Model) => auth.getApiKey(model.provider),
			auditSink: ctx.identity.token === DEV_TOKEN ? undefined : createBackendAuditSink({ client: backend }),
		};
		return ctx.resume
			? AgentSession.resume(ctx.sessionFile, sessionOptions)
			: AgentSession.create({ ...sessionOptions, sessionFile: ctx.sessionFile, sessionId: ctx.sessionId });
	};
}
