/**
 * One AgentSession per user, with multi-socket fan-out and approval bridge.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import type { ToolCall } from "@ezcross/ezc-ai";
import type { AgentMessage } from "@ezcross/ezc-core";
import type { AgentSession, ApprovalDecision, ApprovalRequest, QuestionAnswer, QuestionRequest } from "@ezcross/ezc-harness";
import type { ClientFrame, ContextUsage, HostFrame, SessionState, WireMessage } from "@ezcross/ezc-wire";
import { encodeFrame } from "@ezcross/ezc-wire";
import type { ModelChoice } from "./model-choice.ts";
import type { ModelSignIn } from "./model-sign-in.ts";
import { type MessageId, sessionEventToHostFrames, stamp } from "./session-events.ts";
import type { RedeemedIdentity } from "./types.ts";

export type SocketSend = (data: string) => void;

interface PendingApproval {
	resolve: (decision: ApprovalDecision) => void;
}

interface PendingQuestion {
	resolve: (answer: QuestionAnswer) => void;
}

export interface BoundSocket {
	id: string;
	send: SocketSend;
}

/**
 * Holds the live AgentSession for one user and every WebSocket attached to it.
 * Disconnect removes the socket but never aborts a running prompt.
 */
export class UserSession {
	readonly identity: RedeemedIdentity;
	readonly #createFresh: () => Promise<AgentSession>;
	readonly #signIn: ModelSignIn | undefined;
	readonly #choice: ModelChoice | undefined;
	/** Reasoning level of the current run; a pick made meanwhile waits for the next prompt. */
	level: string | undefined;
	readonly #sockets = new Map<string, BoundSocket>();
	readonly #pending = new Map<string, PendingApproval>();
	/** Approval-request frames not yet answered, in raise order; re-sent to sockets that attach later. */
	readonly #approvalFrames = new Map<string, Extract<HostFrame, { t: "approval-request" }>>();
	/** Open `ask_user` questions by tool call id, waiting for an `answer` frame. */
	readonly #questions = new Map<string, PendingQuestion>();
	/** Question-request frames not yet answered, in raise order; re-sent to sockets that attach later. */
	readonly #questionFrames = new Map<string, Extract<HostFrame, { t: "question-request" }>>();
	#session: AgentSession;
	#unsubscribe: (() => void) | undefined;
	#promptChain: Promise<void> = Promise.resolve();
	/** Prompts and session switches queued or running. */
	#queued = 0;

	constructor(
		identity: RedeemedIdentity,
		session: AgentSession,
		createFresh: () => Promise<AgentSession>,
		signIn?: ModelSignIn,
		choice?: ModelChoice,
	) {
		this.identity = identity;
		this.#session = session;
		this.#createFresh = createFresh;
		this.#signIn = signIn;
		this.#choice = choice;
		this.#unsubscribe = this.#subscribe(session);
	}

	get session(): AgentSession {
		return this.#session;
	}

	#subscribe(session: AgentSession): () => void {
		const messageId: MessageId = phase => {
			const index = phase === "open" ? session.messages.length : session.messages.length - 1;
			return `${session.sessionId}:${index}`;
		};
		return session.subscribe(event => {
			for (const frame of sessionEventToHostFrames(event, messageId)) {
				// Remember an open approval before broadcasting: a socket that attaches later gets it from `replay`.
				if (frame.t === "approval-request") this.#approvalFrames.set(frame.id, frame);
				else if (frame.t === "approval-end") this.#approvalFrames.delete(frame.id);
				if (frame.t === "question-request") this.#questionFrames.set(frame.id, frame);
				else if (frame.t === "question-end") this.#questionFrames.delete(frame.id);
				this.broadcast(frame);
			}
			if (event.type === "message_end" && event.message.role === "assistant" && this.#contextUsage()) {
				this.broadcast({ t: "state", state: this.snapshotState() });
			}
			if (event.type === "tool_approval_resolved") {
				this.#pending.delete(event.toolCallId);
			}
			if (event.type === "question_resolved") {
				this.#questions.delete(event.toolCallId);
			}
		});
	}

	/** Approver wired into AgentSession.create — waits for approve/deny frames. */
	approver = async (request: ApprovalRequest, signal?: AbortSignal): Promise<ApprovalDecision> => {
		const existing = this.#pending.get(request.toolCallId);
		if (existing) {
			// Same tool call should not double-register; fail closed.
			return { approved: false, approver: "server", reason: "duplicate approval request" };
		}

		return new Promise<ApprovalDecision>((resolve, reject) => {
			const onAbort = () => {
				this.#pending.delete(request.toolCallId);
				resolve({ approved: false, approver: "server", reason: "aborted" });
			};
			if (signal?.aborted) {
				onAbort();
				return;
			}
			signal?.addEventListener("abort", onAbort, { once: true });
			this.#pending.set(request.toolCallId, {
				resolve: decision => {
					signal?.removeEventListener("abort", onAbort);
					resolve(decision);
				},
			});
			// Approval-request frame is also emitted via session.subscribe from tool_approval_requested.
			void reject;
		});
	};

	/**
	 * Asker wired into AgentSession.create: parks on the user's `answer` frame. Resolves cancelled when the
	 * run aborts (Stop never waits on a human); the session's `question_resolved` then closes the card in every tab.
	 */
	asker = (request: QuestionRequest, signal?: AbortSignal): Promise<QuestionAnswer> => {
		const id = request.toolCallId;
		const { promise, resolve } = Promise.withResolvers<QuestionAnswer>();
		if (signal?.aborted || this.#questions.has(id)) {
			// A duplicate id should never happen; fail closed rather than strand the run.
			resolve({ cancelled: true });
			return promise;
		}
		const onAbort = () => {
			this.#questions.delete(id);
			resolve({ cancelled: true });
		};
		signal?.addEventListener("abort", onAbort, { once: true });
		this.#questions.set(id, {
			resolve: answer => {
				signal?.removeEventListener("abort", onAbort);
				resolve(answer);
			},
		});
		return promise;
	};

	attach(socket: BoundSocket): void {
		this.#sockets.set(socket.id, socket);
	}

	detach(socketId: string): void {
		this.#sockets.delete(socketId);
	}

	get connectionCount(): number {
		return this.#sockets.size;
	}

	broadcast(frame: HostFrame): void {
		const payload = encodeFrame(frame);
		for (const socket of this.#sockets.values()) {
			try {
				socket.send(payload);
			} catch {
				// Drop broken sockets on next detach.
			}
		}
	}

	send(socketId: string, frame: HostFrame): void {
		const socket = this.#sockets.get(socketId);
		if (socket) this.#sendTo(socket, frame);
	}

	#sendTo(socket: BoundSocket, frame: HostFrame): void {
		try {
			socket.send(encodeFrame(frame));
		} catch {
			// ignore
		}
	}

	/** From the last answer that carried a count; unknown again once another model is picked, whose window may differ. */
	#contextUsage(): ContextUsage | undefined {
		const { contextWindow } = this.#session.model;
		const picked = this.#choice?.current;
		for (const message of this.#session.messages.toReversed()) {
			if (message.role !== "assistant") continue;
			const { context, totalTokens } = message.usage;
			if (!context && !(contextWindow > 0 && totalTokens > 0)) continue;
			if (picked && picked.id !== message.model) return undefined;
			const { used, size } = context ?? { used: totalTokens, size: contextWindow };
			return { tokens: used, contextWindow: size, percent: (used / size) * 100 };
		}
		return undefined;
	}

	snapshotState(): SessionState {
		const model = this.#session.model;
		const contextUsage = this.#contextUsage();
		const models = this.#choice?.models;
		const picked = this.#choice?.current;
		return {
			isStreaming: this.#session.agent.state.isStreaming,
			queuedMessageCount: this.#session.agent.hasQueuedMessages() ? 1 : 0,
			sessionId: this.#session.sessionId,
			model: {
				id: picked?.id ?? model.id,
				name: models?.find(option => option.id === picked?.id)?.name ?? model.name,
				provider: model.provider,
				contextWindow: model.contextWindow,
			},
			...(picked?.level ? { thinkingLevel: picked.level } : {}),
			...(models ? { models } : {}),
			...(contextUsage ? { contextUsage } : {}),
			...(this.#signIn?.state ? { signIn: this.#signIn.state } : {}),
		};
	}

	/**
	 * The whole transcript right now, built synchronously so nothing interleaves.
	 * Ids come from the position in `session.messages`, the same rule the live frames use.
	 */
	snapshotFrame(): Extract<HostFrame, { t: "snapshot" }> {
		const sessionId = this.#session.sessionId;
		const { messages: all, streamMessage, pendingToolCalls, isStreaming } = this.#session.agent.state;
		const messages: WireMessage[] = [];
		all.forEach((message, index) => {
			if (isWireMessage(message)) messages.push(stamp(message, `${sessionId}:${index}`));
		});
		const frame: Extract<HostFrame, { t: "snapshot" }> = { t: "snapshot", sessionId, isStreaming, messages, activeTools: [] };
		if (streamMessage && streamMessage.role === "assistant") {
			frame.stream = stamp(streamMessage, `${sessionId}:${all.length}`);
		}
		if (pendingToolCalls.size > 0) {
			const calls = lastAssistantToolCalls(all);
			for (const call of calls) {
				if (pendingToolCalls.has(call.id)) {
					frame.activeTools.push({ toolCallId: call.id, toolName: call.name, args: call.arguments });
				}
			}
		}
		return frame;
	}

	/**
	 * After `welcome`, in the same tick: the transcript, then every approval that is still
	 * waiting (same ids as the original requests).
	 */
	replay(socketId: string): void {
		const socket = this.#sockets.get(socketId);
		if (!socket) return;
		this.#sendTo(socket, this.snapshotFrame());
		for (const request of this.#approvalFrames.values()) this.#sendTo(socket, request);
		for (const request of this.#questionFrames.values()) this.#sendTo(socket, request);
	}

	/** Dispatch a post-hello client frame onto the session. */
	dispatch(socketId: string, frame: ClientFrame): void {
		switch (frame.t) {
			case "hello":
				this.send(socketId, { t: "error", message: "Already welcomed", code: "already_hello" });
				return;
			case "prompt":
				this.#enqueuePrompt(socketId, frame.text);
				return;
			case "steer":
				this.#session.steer(frame.text);
				return;
			case "followUp":
				this.#session.followUp(frame.text);
				return;
			case "abort":
				this.#session.abort();
				return;
			case "approve":
				this.#resolveApproval(socketId, frame.id, true);
				return;
			case "deny":
				this.#resolveApproval(socketId, frame.id, false, frame.reason);
				return;
			case "answer":
				this.#resolveQuestion(socketId, frame);
				return;
			case "new_session":
				this.#newSession(socketId);
				return;
			case "sign_in":
				if (this.#signIn) void this.#signIn.start();
				else this.send(socketId, { t: "error", message: "This model has no sign-in here", code: "sign_in_unavailable" });
				return;
			case "set_model":
				if (this.#choice?.pick(frame.id, frame.level)) this.broadcast({ t: "state", state: this.snapshotState() });
				else this.send(socketId, { t: "error", message: "This model or reasoning level is not available", code: "model_unknown" });
				return;
			default: {
				const _never: never = frame;
				void _never;
				this.send(socketId, { t: "error", message: "Unhandled frame", code: "unhandled" });
			}
		}
	}

	#resolveQuestion(socketId: string, frame: Extract<ClientFrame, { t: "answer" }>): void {
		const pending = this.#questions.get(frame.id);
		const open = this.#questionFrames.get(frame.id);
		if (!pending || !open) {
			// Answered in another tab, cancelled by Stop, or never asked.
			this.send(socketId, { t: "error", message: `No pending question ${frame.id}`, code: "question_unknown" });
			return;
		}
		const custom = frame.custom?.trim();
		if (frame.selected !== undefined ? !open.options.some(option => option.label === frame.selected) : !custom) {
			// Bad answer from one tab: the question stays open for a good one.
			this.send(socketId, { t: "error", message: `Answer does not fit question ${frame.id}`, code: "answer_invalid" });
			return;
		}
		this.#questions.delete(frame.id);
		pending.resolve({
			...(frame.selected !== undefined ? { selected: frame.selected } : { custom }),
			answeredBy: this.identity.email,
		});
	}

	#resolveApproval(socketId: string, id: string, approved: boolean, reason?: string): void {
		const pending = this.#pending.get(id);
		if (!pending) {
			this.send(socketId, { t: "error", message: `No pending approval ${id}`, code: "approval_unknown" });
			return;
		}
		this.#pending.delete(id);
		const decision: ApprovalDecision = {
			approved,
			// Stable id for the audit trail; the email can change, the user id cannot.
			approver: `user:${this.identity.userId}`,
			reason,
		};
		pending.resolve(decision);
	}

	#enqueuePrompt(socketId: string, text: string): void {
		this.#enqueue(async () => {
			try {
				const picked = this.#choice?.current;
				const { model } = this.#session;
				if (picked && picked.id !== model.id) this.#session.setModel({ ...model, id: picked.id });
				this.level = picked?.level;
				await this.#session.prompt(text);
			} catch (error) {
				const message = error instanceof Error ? error.message : String(error);
				this.send(socketId, { t: "error", message, code: "prompt_failed" });
			}
		});
	}

	/** Start a fresh conversation unless a run is active or work is queued. */
	#newSession(socketId: string): void {
		if (this.#queued > 0 || this.#session.agent.state.isStreaming) {
			this.send(socketId, { t: "error", message: "A run is active; stop it before starting a new conversation", code: "session_busy" });
			return;
		}
		this.#enqueue(async () => {
			try {
				this.#replaceSession(await this.#createFresh());
			} catch (error) {
				const message = error instanceof Error ? error.message : String(error);
				this.send(socketId, { t: "error", message, code: "new_session_failed" });
			}
		});
	}

	/** Runs `task` after everything queued before it; `#queued` counts it until it settles. */
	#enqueue(task: () => Promise<void>): void {
		this.#queued += 1;
		this.#promptChain = this.#promptChain.then(task).finally(() => {
			this.#queued -= 1;
		});
	}

	#replaceSession(next: AgentSession): void {
		this.#unsubscribe?.();
		void this.#session.close();
		for (const pending of this.#pending.values()) {
			pending.resolve({ approved: false, approver: "server", reason: "session replaced" });
		}
		this.#pending.clear();
		this.#approvalFrames.clear();
		for (const pending of this.#questions.values()) pending.resolve({ cancelled: true });
		this.#questions.clear();
		this.#questionFrames.clear();
		this.#session = next;
		this.#unsubscribe = this.#subscribe(next);
		this.broadcast(this.snapshotFrame());
		this.broadcast({ t: "state", state: this.snapshotState() });
	}

	dispose(): void {
		void this.#session.close();
		this.#unsubscribe?.();
		this.#unsubscribe = undefined;
		for (const pending of this.#pending.values()) {
			pending.resolve({ approved: false, approver: "server", reason: "session disposed" });
		}
		this.#pending.clear();
		this.#approvalFrames.clear();
		for (const pending of this.#questions.values()) pending.resolve({ cancelled: true });
		this.#questions.clear();
		this.#questionFrames.clear();
		this.#sockets.clear();
	}
}

function isWireMessage(message: { role: string }): boolean {
	return message.role === "user" || message.role === "assistant" || message.role === "toolResult";
}

/** Tool-call blocks of the newest assistant message: the calls a running tool belongs to. */
function lastAssistantToolCalls(messages: readonly AgentMessage[]): ToolCall[] {
	for (let i = messages.length - 1; i >= 0; i--) {
		const message = messages[i];
		if (message?.role === "assistant") {
			return message.content.filter((block): block is ToolCall => block.type === "toolCall");
		}
	}
	return [];
}
