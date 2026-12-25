/**
 * Shared wire types for the ezcross-ems agent session protocol.
 *
 * Design adapted from oh-my-pi (omp) packages/wire — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-wire; no omp source copied verbatim.
 *
 * Dependency-free JSON shapes for host ↔ client transport (WebSocket / stdio).
 * Unknown frame/event variants should be skipped by consumers via a tolerant
 * `default:` branch after a successful decode of known tags.
 */

// ═══════════════════════════════════════════════════════════════════════════
// Content blocks
// ═══════════════════════════════════════════════════════════════════════════

export interface TextContent {
	type: "text";
	text: string;
}

export interface ImageContent {
	type: "image";
	/** Base64-encoded image data. */
	data: string;
	/** e.g. "image/png". */
	mimeType: string;
}

export interface ThinkingContent {
	type: "thinking";
	thinking: string;
}

export interface ToolCallContent {
	type: "toolCall";
	id: string;
	name: string;
	arguments: Record<string, unknown>;
	intent?: string;
}

export type AssistantContent = TextContent | ThinkingContent | ToolCallContent;

export type StopReason = "stop" | "length" | "toolUse" | "error" | "aborted";

export interface WireUsage {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
	totalTokens: number;
	cost: { total: number };
}

// ═══════════════════════════════════════════════════════════════════════════
// Messages
// ═══════════════════════════════════════════════════════════════════════════

export interface UserMessage {
	role: "user";
	content: string | (TextContent | ImageContent)[];
	/** True if the message was injected by the system (e.g. auto-continue). */
	synthetic?: boolean;
	/** Unix timestamp in milliseconds. */
	timestamp: number;
	/** Stable id once persisted or while streaming. */
	id?: string;
}

export interface AssistantMessage {
	role: "assistant";
	content: AssistantContent[];
	model: string;
	usage?: WireUsage;
	stopReason: StopReason;
	errorMessage?: string;
	timestamp: number;
	id?: string;
}

export interface ToolResultMessage {
	role: "toolResult";
	toolCallId: string;
	toolName: string;
	content: (TextContent | ImageContent)[];
	details?: unknown;
	isError: boolean;
	timestamp: number;
	id?: string;
}

export type WireMessage = UserMessage | AssistantMessage | ToolResultMessage;

// ═══════════════════════════════════════════════════════════════════════════
// Agent events (omp-shaped handled subset)
// ═══════════════════════════════════════════════════════════════════════════

export type NoticeLevel = "info" | "warning" | "error";

/**
 * Live agent lifecycle events mirrored to clients.
 * `message_update` carries the FULL accumulating partial message (no delta tracking).
 */
export type AgentEvent =
	| { type: "agent_start" }
	| { type: "agent_end" }
	| { type: "turn_start" }
	| { type: "turn_end" }
	| { type: "message_start"; message: WireMessage }
	| { type: "message_update"; message: WireMessage }
	| { type: "message_end"; message: WireMessage }
	| { type: "tool_execution_start"; toolCallId: string; toolName: string; args: unknown; intent?: string }
	| {
			type: "tool_execution_update";
			toolCallId: string;
			toolName: string;
			args: unknown;
			partialResult: unknown;
	  }
	| {
			type: "tool_execution_end";
			toolCallId: string;
			toolName: string;
			result: unknown;
			isError?: boolean;
	  }
	| { type: "notice"; level: NoticeLevel; message: string; source?: string };

// ═══════════════════════════════════════════════════════════════════════════
// Session state
// ═══════════════════════════════════════════════════════════════════════════

export interface WireModel {
	id: string;
	name: string;
	provider: string;
	contextWindow: number | null;
}

export interface ContextUsage {
	tokens: number | null;
	contextWindow: number | null;
	percent: number | null;
}

/** The model's account needs the user: sign-in to do, or under way in their browser. */
export interface ModelSignInState {
	/** e.g. `ChatGPT`. */
	account: string;
	status: "required" | "pending";
	/** Why the last attempt failed. */
	error?: string;
}

/** A reasoning level a model supports. */
export interface ReasoningLevel {
	id: string;
	name: string;
	description?: string;
}

/** A model the user may pick with `set_model`. */
export interface ModelOption {
	id: string;
	name: string;
	description?: string;
	/** Empty when the model has no such setting. */
	levels: ReasoningLevel[];
}

/** Debounced footer / status snapshot broadcast by the host. */
export interface SessionState {
	isStreaming: boolean;
	queuedMessageCount: number;
	sessionName?: string;
	sessionId?: string;
	/** Host cwd — display only. */
	cwd?: string;
	model?: WireModel;
	/** Id of the reasoning level in use; absent leaves it to the model. */
	thinkingLevel?: string;
	/** Models to pick from; absent while unknown and when the host has one fixed model. */
	models?: ModelOption[];
	contextUsage?: ContextUsage;
	isAborting?: boolean;
	/** Absent when the model needs no sign-in or already has one. */
	signIn?: ModelSignInState;
}

/** How a prompt/run ended, as reported by an outcome frame. */
export type RunOutcomeStatus = "completed" | "aborted" | "error" | "infeasible" | "not_better_than_baseline" | "ok";

/**
 * Tool/run result envelope (EMS harness §7).
 * Carried on host `outcome` frames and optionally inside tool_execution_end.result.
 */
export interface OutcomeEnvelope {
	outcome: RunOutcomeStatus | string;
	data?: unknown;
	units?: unknown;
	hint?: string;
}

/** Tool autonomy level from harness policy (EMS). */
export type ToolLevel = "read" | "simulate" | "write_task" | "dispatch";

/** A tool call that is running right now, as listed in a `snapshot`. */
export interface ActiveToolCall {
	toolCallId: string;
	toolName: string;
	args: unknown;
	intent?: string;
}

/** One choice of a question; `label` is what an `answer` frame sends back. */
export interface QuestionOption {
	label: string;
	description?: string;
}

/** A pre-flight `confirm` issue the user is asked to accept. */
export interface ConfirmIssue {
	id: string;
	message: string;
}

// ═══════════════════════════════════════════════════════════════════════════
// Host → client frames
// ═══════════════════════════════════════════════════════════════════════════

/**
 * Frames the host (ezc-server / agent runtime) sends to clients.
 * Discriminated on `t`, matching omp collab HostFrame style.
 */
export type HostFrame =
	/**
	 * First frame after connect. Clients reject when `proto` ≠ {@link WIRE_PROTO}.
	 */
	| {
			t: "welcome";
			proto: number;
			state?: SessionState;
			sessionId?: string;
	  }
	/** Live agent event stream (message start/update/end, tools, notices). */
	| { t: "event"; event: AgentEvent }
	/** Debounced session status snapshot. */
	| { t: "state"; state: SessionState }
	/**
	 * Policy gate: client must answer with approve/deny using the same `id`.
	 */
	| {
			t: "approval-request";
			id: string;
			toolCallId: string;
			toolName: string;
			args: unknown;
			level?: ToolLevel | string;
			intent?: string;
	  }
	/**
	 * Terminal or intermediate tool/run outcome (EMS envelope).
	 * Correlate with `id` (approval or prompt) and/or `toolCallId`.
	 */
	| {
			t: "outcome";
			outcome: RunOutcomeStatus | string;
			id?: string;
			toolCallId?: string;
			toolName?: string;
			data?: unknown;
			units?: unknown;
			hint?: string;
	  }
	/**
	 * Full transcript of the active session. Sent right after `welcome` and again to every
	 * attached socket after `new_session`. Replaces the client's entries wholesale.
	 */
	| {
			t: "snapshot";
			sessionId: string;
			isStreaming: boolean;
			/** `user | assistant | toolResult` messages, each with `id = "<sessionId>:<index>"`. */
			messages: WireMessage[];
			/** Partial assistant reply of the running turn, when one is streaming. */
			stream?: WireMessage;
			activeTools: ActiveToolCall[];
	  }
	/** An approval-request was settled (any socket); clients close the card with this `id`. */
	| { t: "approval-end"; id: string; approved: boolean; reason?: string }
	/**
	 * The agent asks the user a question (`ask_user`) and is parked on the answer: clients show it
	 * and reply with an `answer` frame carrying the same `id`. `id` is the asking tool call's id.
	 * Re-sent to every socket that attaches while the question is open.
	 */
	| {
			t: "question-request";
			id: string;
			question: string;
			options: QuestionOption[];
			/** Zero-based index into `options` the agent recommends. */
			recommended?: number;
			/** Set when the question is "accept these pre-flight issues?": the issue texts to show beside `Accept` / `Don't accept`. */
			confirmIssues?: ConfirmIssue[];
	  }
	/** A question-request was settled (answered in any tab, or cancelled by Stop); clients close the card with this `id`. */
	| { t: "question-end"; id: string }
	| { t: "error"; message: string; code?: string }
	| { t: "bye"; reason?: string };

// ═══════════════════════════════════════════════════════════════════════════
// Client → host frames
// ═══════════════════════════════════════════════════════════════════════════

/**
 * Frames the client (drawer / CLI) sends to the host.
 * Named ClientFrame (EMS multi-user WS) rather than omp GuestFrame (collab).
 */
export type ClientFrame =
	/**
	 * First frame on the socket. Host rejects when `proto` ≠ {@link WIRE_PROTO}.
	 */
| { t: "hello"; proto: number; name?: string; ticket?: string }
	| { t: "prompt"; text: string; images?: ImageContent[] }
	/** Allow a pending approval-request. */
	| { t: "approve"; id: string }
	/** Reject a pending approval-request. */
	| { t: "deny"; id: string; reason?: string }
	| { t: "abort" }
	/** Inject mid-run (omp Agent.steer). */
	| { t: "steer"; text: string; images?: ImageContent[] }
	/** Inject when the run would stop (omp Agent.followUp). */
	| { t: "followUp"; text: string; images?: ImageContent[] }
	/** Answer a pending question-request: one of its option labels in `selected`, or free text in `custom`. */
	| { t: "answer"; id: string; selected?: string; custom?: string }
	/** Start a fresh conversation file; rejected with `session_busy` while a run is active. */
	| { t: "new_session" }
	/** Open the model account's sign-in in the browser of the host machine; progress comes as `state` frames. */
	| { t: "sign_in" }
	/** Pick a model of `SessionState.models`, from the next prompt on. Without `level` the current one is kept if the model has it. */
	| { t: "set_model"; id: string; level?: string };

export type WireFrame = HostFrame | ClientFrame;

/**
 * Wire protocol version carried in `hello` / `welcome`.
 * Bump only when old hosts and clients must reject each other.
 *
 * - `1`: initial EMS session protocol (HostFrame/ClientFrame as defined here).
 * - `2`: `snapshot` + `approval-end` host frames, `new_session` client frame, stable
 *   `<sessionId>:<index>` message ids; `question-request` / `question-end` host frames and the
 *   `answer` client frame (`ask_user`). Added to 2 without a bump: no release has shipped proto 2 yet,
 *   host and drawer deploy together, and a client that predates them skips the unknown frames and
 *   shows no question card. `SessionState.signIn` with `sign_in`, and `SessionState.models` with `set_model`,
 *   joined it the same way.
 */
export const WIRE_PROTO = 2;

/** Parameter key used for intent tracing on tool args (omp INTENT_FIELD). */
export const INTENT_FIELD = "i";
