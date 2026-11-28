/**
 * Compact terminal rendering of AgentSession events.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/print-mode event
 * shaping — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

import { appendFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import type { AgentMessage } from "@ezcross/ezc-core";
import type { AgentSessionEvent } from "@ezcross/ezc-harness";
import type { WriteFn } from "./io.ts";

function compactArgs(args: unknown): string {
	try {
		const text = JSON.stringify(args);
		return text.length > 120 ? `${text.slice(0, 117)}...` : text;
	} catch {
		return String(args);
	}
}

function assistantText(message: AgentMessage): string {
	if (message.role !== "assistant") return "";
	const parts: string[] = [];
	for (const block of message.content) {
		if (block.type === "text") parts.push(block.text);
	}
	return parts.join("");
}

export interface RenderOptions {
	stdout: WriteFn;
	/** Where audit-copy status lines go (default: stdout). */
	stderr?: WriteFn;
	/** When true, emit every event as one JSON line (print `--json`). */
	json?: boolean;
	/** Append raw events as JSONL. */
	traceFile?: string;
}

export interface SessionRenderer {
	handle(event: AgentSessionEvent): void;
	/** Final assistant text collected during the last prompt. */
	lastAssistantText(): string;
	/** All agent messages seen via message_end (for `--json` transcript). */
	transcript(): AgentMessage[];
}

/** Attach a streaming-friendly renderer; returns a disposable handle. */
export function createSessionRenderer(options: RenderOptions): SessionRenderer {
	let sawTextDelta = false;
	let lastText = "";
	const messages: AgentMessage[] = [];

	if (options.traceFile) {
		mkdirSync(dirname(options.traceFile), { recursive: true });
	}

	function trace(event: AgentSessionEvent): void {
		if (!options.traceFile) return;
		appendFileSync(options.traceFile, `${JSON.stringify(event)}\n`, "utf8");
	}

	function handle(event: AgentSessionEvent): void {
		trace(event);
		if (options.json) {
			options.stdout(`${JSON.stringify(event)}\n`);
			if (event.type === "message_end") messages.push(event.message);
			return;
		}

		switch (event.type) {
			case "message_update": {
				const streamEvent = event.assistantMessageEvent;
				if (streamEvent.type === "text_delta") {
					options.stdout(streamEvent.delta);
					sawTextDelta = true;
				}
				break;
			}
			case "message_end": {
				messages.push(event.message);
				if (event.message.role === "assistant") {
					const text = assistantText(event.message);
					if (text) lastText = text;
					if (sawTextDelta) {
						options.stdout("\n");
					} else if (text) {
						options.stdout(`${text}\n`);
					}
					sawTextDelta = false;
				}
				break;
			}
			case "tool_execution_start": {
				options.stdout(`→ ${event.toolName} ${compactArgs(event.args)}\n`);
				break;
			}
			case "tool_execution_end": {
				const err = "isError" in event && event.isError ? " error" : "";
				options.stdout(`← ${event.toolName}${err}\n`);
				break;
			}
			case "tool_approval_requested": {
				options.stdout(
					`? approve ${event.toolName} (${event.level}) ${compactArgs(event.input)}\n`,
				);
				break;
			}
			case "session_outcome": {
				if (event.reason !== "completed") {
					options.stdout(`[outcome: ${event.reason}]\n`);
				}
				break;
			}
			case "audit_status": {
				const detail = event.lastError ? `: ${event.lastError}` : "";
				const line =
					event.state === "degraded"
						? `[audit copy degraded, ${event.pending} entries pending${detail}]\n`
						: "[audit copy caught up]\n";
				(options.stderr ?? options.stdout)(line);
				break;
			}
			default:
				break;
		}
	}

	return {
		handle,
		lastAssistantText: () => lastText,
		transcript: () => messages,
	};
}
