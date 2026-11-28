/**
 * Lazy one-session-per-user registry.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import { existsSync, readdirSync } from "node:fs";
import { join } from "node:path";
import type { Model, StreamFn } from "@ezcross/ezc-ai";
import type {
	AgentSession,
	ApprovalDecision,
	ApprovalRequest,
	ExtensionFactory,
	EzcTool,
	QuestionAnswer,
	QuestionRequest,
} from "@ezcross/ezc-harness";
import type { RedeemedIdentity, SessionFactory } from "./types.ts";
import { UserSession } from "./user-session.ts";

export interface SessionHubOptions {
	sessionDir: string;
	model: Model;
	streamFn: StreamFn;
	sessionFactory: SessionFactory;
	tools?: EzcTool[];
	extensions?: ExtensionFactory[];
}

export interface SessionPlan {
	sessionFile: string;
	sessionId: string;
	resume: boolean;
}

const LOG_SUFFIX = ".jsonl";

export class SessionHub {
	readonly #options: SessionHubOptions;
	readonly #byUser = new Map<string, UserSession>();
	readonly #creating = new Map<string, Promise<UserSession>>();

	constructor(options: SessionHubOptions) {
		this.#options = options;
	}

	sessionCount(): number {
		return this.#byUser.size;
	}

	connectionCount(userId: string): number {
		return this.#byUser.get(userId)?.connectionCount ?? 0;
	}

	get(userId: string): UserSession | undefined {
		return this.#byUser.get(userId);
	}

	async getOrCreate(identity: RedeemedIdentity): Promise<UserSession> {
		const existing = this.#byUser.get(identity.userId);
		if (existing) {
			existing.identity.token = identity.token;
			existing.identity.email = identity.email;
			return existing;
		}

		const inflight = this.#creating.get(identity.userId);
		if (inflight) return inflight;

		const task = this.#create(identity);
		this.#creating.set(identity.userId, task);
		try {
			const created = await task;
			this.#byUser.set(identity.userId, created);
			return created;
		} finally {
			this.#creating.delete(identity.userId);
		}
	}

	async #create(identity: RedeemedIdentity): Promise<UserSession> {
		let userSession!: UserSession;
		const open = (fresh: boolean): Promise<AgentSession> => {
			const approver = (request: ApprovalRequest, signal?: AbortSignal): Promise<ApprovalDecision> =>
				userSession.approver(request, signal);
			const asker = (request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer> =>
				userSession.asker(request, signal);
			return this.#options.sessionFactory({
				identity,
				model: this.#options.model,
				streamFn: this.#options.streamFn,
				approver,
				asker,
				...SessionHub.planSession(this.#options.sessionDir, identity.userId, fresh),
			});
		};

		const session = await open(false);
		userSession = new UserSession(identity, session, () => open(true));
		return userSession;
	}

	/**
	 * Where the user's next session lives: `<sessionDir>/<user>/<ts>-<uuid>.jsonl`.
	 * The newest existing file is resumed unless `fresh`; a fresh file is named after a
	 * timestamp later than every existing one so "newest" is always the last created.
	 */
	static planSession(sessionDir: string, userId: string, fresh: boolean): SessionPlan {
		const dir = join(sessionDir, userId.replace(/[^a-zA-Z0-9._-]/g, "_"));
		const newest = existsSync(dir) ? newestLog(dir) : undefined;
		if (newest && !fresh) {
			const uuid = newest.slice(newest.indexOf("-") + 1, -LOG_SUFFIX.length);
			return { sessionFile: join(dir, newest), sessionId: `${userId}-${uuid}`, resume: true };
		}
		const after = newest ? Number.parseInt(newest, 10) : 0;
		const uuid = crypto.randomUUID();
		const ts = Math.max(Date.now(), Number.isFinite(after) ? after + 1 : 0);
		return { sessionFile: join(dir, `${ts}-${uuid}${LOG_SUFFIX}`), sessionId: `${userId}-${uuid}`, resume: false };
	}
}

/** File name of the most recently created log in `dir` (names start with a millisecond timestamp). */
function newestLog(dir: string): string | undefined {
	const logs = readdirSync(dir).filter(name => name.endsWith(LOG_SUFFIX) && /^\d+-/.test(name));
	logs.sort((a, b) => Number.parseInt(a, 10) - Number.parseInt(b, 10) || (a < b ? -1 : 1));
	return logs[logs.length - 1];
}
