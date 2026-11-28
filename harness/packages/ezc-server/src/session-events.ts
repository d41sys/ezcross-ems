/**
 * Session-event forwarding: AgentSession events → HostFrame stream.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc/rpc-session-events — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import type { AgentSessionEvent } from "@ezcross/ezc-harness";
import type { AgentEvent, HostFrame, WireMessage } from "@ezcross/ezc-wire";

/**
 * Stable message id for the event being projected: `"open"` is the id of the message that
 * is being built (its index will be `messages.length`), `"settled"` the id of the message
 * the agent just appended (index `messages.length - 1`). The caller reads `session.messages`
 * at event time; the agent reduces its state before listeners fire.
 */
export type MessageId = (phase: "open" | "settled") => string;

/** Copy of `message` carrying `id`; the agent's own message object is left untouched. */
export function stamp(message: unknown, id: string): WireMessage {
	return { ...(message as WireMessage), id };
}

/**
 * Project a harness session event onto one or more host frames.
 * Core agent events carry extra fields (messages, assistantMessageEvent);
 * the wire protocol keeps the handled subset only.
 */
export function sessionEventToHostFrames(event: AgentSessionEvent, messageId: MessageId): HostFrame[] {
	switch (event.type) {
		case "agent_start":
			return [{ t: "event", event: { type: "agent_start" } }];
		case "agent_end":
			return [{ t: "event", event: { type: "agent_end" } }];
		case "turn_start":
			return [{ t: "event", event: { type: "turn_start" } }];
		case "turn_end":
			return [{ t: "event", event: { type: "turn_end" } }];
		case "message_start":
			return [{ t: "event", event: { type: "message_start", message: stamp(event.message, messageId("open")) } }];
		case "message_update":
			return [{ t: "event", event: { type: "message_update", message: stamp(event.message, messageId("open")) } }];
		case "message_end":
			return [{ t: "event", event: { type: "message_end", message: stamp(event.message, messageId("settled")) } }];
		case "tool_execution_start": {
			const wire: AgentEvent = {
				type: "tool_execution_start",
				toolCallId: event.toolCallId,
				toolName: event.toolName,
				args: event.args,
			};
			if (event.intent !== undefined) wire.intent = event.intent;
			return [{ t: "event", event: wire }];
		}
		case "tool_execution_update":
			return [
				{
					t: "event",
					event: {
						type: "tool_execution_update",
						toolCallId: event.toolCallId,
						toolName: event.toolName,
						args: event.args,
						partialResult: event.partialResult,
					},
				},
			];
		case "tool_execution_end": {
			const wire: AgentEvent = {
				type: "tool_execution_end",
				toolCallId: event.toolCallId,
				toolName: event.toolName,
				result: event.result,
			};
			if (event.isError !== undefined) wire.isError = event.isError;
			return [{ t: "event", event: wire }];
		}
		case "tool_approval_requested":
			return [
				{
					t: "approval-request",
					id: event.toolCallId,
					toolCallId: event.toolCallId,
					toolName: event.toolName,
					args: event.input,
					level: event.level,
				},
			];
		case "tool_approval_resolved": {
			const end: Extract<HostFrame, { t: "approval-end" }> = { t: "approval-end", id: event.toolCallId, approved: event.approved };
			if (event.reason !== undefined) end.reason = event.reason;
			return [
				end,
				// Transcript line for every tab.
				{
					t: "event",
					event: {
						type: "notice",
						level: "info",
						message: event.approved
							? `Approved ${event.toolName}`
							: `Denied ${event.toolName}${event.reason ? `: ${event.reason}` : ""}`,
						source: "approval",
					},
				},
			];
		}
		case "question_requested": {
			const frame: Extract<HostFrame, { t: "question-request" }> = {
				t: "question-request",
				id: event.toolCallId,
				question: event.question,
				options: event.options,
			};
			if (event.recommended !== undefined) frame.recommended = event.recommended;
			if (event.confirmIssues) frame.confirmIssues = event.confirmIssues;
			return [frame];
		}
		case "question_resolved":
			return [{ t: "question-end", id: event.toolCallId }];
		case "session_outcome":
			return [
				{
					t: "outcome",
					outcome: event.reason,
					id: event.sessionId,
				},
			];
		case "audit_status": {
			const degraded = event.state === "degraded";
			const detail = event.lastError ? `: ${event.lastError}` : "";
			return [
				{
					t: "event",
					event: {
						type: "notice",
						level: degraded ? "warning" : "info",
						message: degraded
							? `Audit copy degraded (${event.pending} entries pending)${detail}`
							: "Audit copy caught up",
						source: "audit",
					},
				},
			];
		}
		default: {
			const _exhaustive: never = event;
			void _exhaustive;
			return [];
		}
	}
}
