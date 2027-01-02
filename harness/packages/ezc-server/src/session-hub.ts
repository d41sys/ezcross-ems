/**
 * Lazy one-session-per-user registry.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import { existsSync, readdirSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import type { Model, StreamFn } from "@ezcross/ezc-ai";
import { SessionLogError } from "@ezcross/ezc-harness";
import type {
	AgentSession,
	ApprovalDecision,
	ApprovalRequest,
	ExtensionFactory,
	EzcTool,
	QuestionAnswer,
	QuestionRequest,
} from "@ezcross/ezc-harness";
import { type ModelCatalog, ModelChoice } from "./model-choice.ts";
import type { ModelSignIn } from "./model-sign-in.ts";
import type { RedeemedIdentity, SessionFactory } from "./types.ts";
import { UserSession } from "./user-session.ts";

export interface SessionHubOptions {
	sessionDir: string;
	model: Model;
	streamFn: StreamFn;
	sessionFactory: SessionFactory;
	tools?: EzcTool[];
	extensions?: ExtensionFactory[];
	signIn?: ModelSignIn;
	/** Models the user may pick from; unset when the host has one fixed model. */
	catalog?: ModelCatalog;
}

export interface SessionPlan {
	sessionFile: string;
	sessionId: string;
	resume: boolean;
}

const LOG_SUFFIX = ".jsonl";

interface InflightCreation {
	promise: Promise<UserSession>;
	identity: RedeemedIdentity;
}

export class SessionHub {
	readonly #options: SessionHubOptions;
	readonly #byUser = new Map<string, UserSession>();
	readonly #creating = new Map<string, InflightCreation>();
	#closed = false;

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

	/** Sends every open tab the current session status. */
	broadcastState(): void {
		for (const session of this.#byUser.values()) session.broadcast({ t: "state", state: session.snapshotState() });
	}

	closeAll(): void {
		this.#closed = true;
		for (const session of this.#byUser.values()) {
			session.dispose();
		}
		this.#byUser.clear();
	}

	async getOrCreate(identity: RedeemedIdentity): Promise<UserSession> {
		if (this.#closed) {
			throw new Error("SessionHub is closed");
		}
		if (!identity.userId.trim()) {
			throw new Error("Invalid userId: must be non-empty");
		}

		const existing = this.#byUser.get(identity.userId);
		if (existing) {
			existing.identity.token = identity.token;
			existing.identity.email = identity.email;
			return existing;
		}

		const inflight = this.#creating.get(identity.userId);
		if (inflight) {
			inflight.identity.token = identity.token;
			inflight.identity.email = identity.email;
			const created = await inflight.promise;
			if (this.#closed) {
				throw new Error("SessionHub is closed");
			}
			return created;
		}

		const liveIdentity: RedeemedIdentity = { ...identity };
		const task = (async (): Promise<UserSession> => {
			try {
				const created = await this.#create(liveIdentity);
				if (this.#closed) {
					created.dispose();
					throw new Error("SessionHub is closed");
				}
				this.#byUser.set(identity.userId, created);
				return created;
			} finally {
				this.#creating.delete(identity.userId);
			}
		})();
		this.#creating.set(identity.userId, { promise: task, identity: liveIdentity });
		return task;
	}

	async #create(identity: RedeemedIdentity): Promise<UserSession> {
		let userSession!: UserSession;
		const { sessionDir, streamFn, signIn, catalog } = this.#options;
		const open = (fresh: boolean): Promise<AgentSession> => {
			const approver = (request: ApprovalRequest, signal?: AbortSignal): Promise<ApprovalDecision> =>
				userSession.approver(request, signal);
			const asker = (request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer> =>
				userSession.asker(request, signal);
			return this.#options.sessionFactory({
				identity,
				model: this.#options.model,
				streamFn: catalog
					? (model, context, options) => streamFn(model, context, { ...options, reasoning: userSession.level })
					: streamFn,
				approver,
				asker,
				...SessionHub.planSession(sessionDir, identity.userId, fresh),
			});
		};

		const session = await open(false).catch((error: unknown) => {
			// Else every later visit would fail on the same file.
			if (!(error instanceof SessionLogError)) throw error;
			process.stderr.write(`[session-hub] a new chat is started: ${error.message}\n`);
			return open(true);
		});
		const userDir = dirname(SessionHub.planSession(sessionDir, identity.userId, false).sessionFile);
		const choice = catalog && new ModelChoice(catalog, join(userDir, "model.json"));
		userSession = new UserSession(identity, session, () => open(true), signIn, choice);
		return userSession;
	}

	/**
	 * Where the user's next session lives: `<sessionDir>/<user>/<ts>-<uuid>.jsonl`.
	 * The newest existing file is resumed unless `fresh`; a fresh file is named after a
	 * timestamp later than every existing one so "newest" is always the last created.
	 */
	static planSession(sessionDir: string, userId: string, fresh: boolean): SessionPlan {
		if (!sessionDir.trim()) {
			throw new Error("Invalid sessionDir: must be non-empty");
		}
		const trimmed = userId.trim();
		if (!trimmed) {
			throw new Error("Invalid userId: must be non-empty");
		}
		const rootDir = resolve(sessionDir);
		let segment = trimmed.replace(/[^a-zA-Z0-9._-]/g, "_");
		if (segment.startsWith(".")) {
			segment = `u_${segment}`;
		}
		const dir = resolve(rootDir, segment);
		const rel = relative(rootDir, dir);
		if (!rel || rel === "." || rel === ".." || rel.startsWith(`..${sep}`) || isAbsolute(rel) || rel.includes(sep)) {
			throw new Error(`Unsafe session directory for userId: ${userId}`);
		}

		const newest = existsSync(dir) ? newestLog(dir) : undefined;
		if (newest && !fresh) {
			const uuid = newest.slice(newest.indexOf("-") + 1, -LOG_SUFFIX.length);
			return { sessionFile: join(dir, newest), sessionId: `${trimmed}-${uuid}`, resume: true };
		}
		const after = newest ? Number.parseInt(newest, 10) : 0;
		const uuid = crypto.randomUUID();
		const ts = Math.max(Date.now(), Number.isFinite(after) ? after + 1 : 0);
		return { sessionFile: join(dir, `${ts}-${uuid}${LOG_SUFFIX}`), sessionId: `${trimmed}-${uuid}`, resume: false };
	}
}

/** File name of the most recently created log in `dir` (names start with a millisecond timestamp). */
function newestLog(dir: string): string | undefined {
	const logs = readdirSync(dir).filter(name => name.endsWith(LOG_SUFFIX) && /^\d+-/.test(name));
	logs.sort((a, b) => Number.parseInt(a, 10) - Number.parseInt(b, 10) || (a < b ? -1 : 1));
	return logs[logs.length - 1];
}
