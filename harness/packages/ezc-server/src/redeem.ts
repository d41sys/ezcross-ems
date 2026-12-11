/**
 * Ticket redemption against the FastAPI backend (or local dev ticket).
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import type { RedeemedIdentity, RedeemTicket } from "./types.ts";

export class TicketRedeemError extends Error {
	readonly status: number;
	readonly code: string;

	constructor(message: string, status = 401, code = "ticket_invalid") {
		super(message);
		this.name = "TicketRedeemError";
		this.status = status;
		this.code = code;
	}
}

/** JWT of the local smoke identity; it is not a backend user, so no audit copy is written for it. */
export const DEV_TOKEN = "dev-token";

export const DEFAULT_REDEEM_TIMEOUT_MS = 10_000;

export interface RedeemOptions {
	backendUrl: string;
	serverSecret: string;
	devRedeem: boolean;
	fetchImpl?: typeof fetch;
	timeoutMs?: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isTimeoutError(error: unknown, signal: AbortSignal): boolean {
	if (signal.aborted) return true;
	return error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
}

function parseUserId(value: unknown): string | undefined {
	if (typeof value === "number") {
		return Number.isInteger(value) ? String(value) : undefined;
	}
	if (typeof value === "string") {
		const trimmed = value.trim();
		return trimmed.length > 0 ? trimmed : undefined;
	}
	return undefined;
}

function parseNonEmptyString(value: unknown): string | undefined {
	if (typeof value !== "string") return undefined;
	const trimmed = value.trim();
	return trimmed.length > 0 ? trimmed : undefined;
}

/**
 * Build the default redeem function.
 * - `EZC_DEV_REDEEM=1` accepts ticket `dev` → `dev@local` without calling the backend.
 * - Otherwise POSTs `${backendUrl}/api/v1/agent/ws-ticket/{ticket}/redeem`.
 */
export function createRedeemTicket(options: RedeemOptions): RedeemTicket {
	const base = options.backendUrl.replace(/\/+$/, "");
	const send = options.fetchImpl ?? fetch;
	const timeoutMs = options.timeoutMs ?? DEFAULT_REDEEM_TIMEOUT_MS;
	if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
		throw new Error(`Invalid redeem timeoutMs: ${String(options.timeoutMs)}`);
	}

	return async (ticket: string): Promise<RedeemedIdentity> => {
		if (!ticket || !ticket.trim()) {
			throw new TicketRedeemError("Missing ticket", 400, "ticket_missing");
		}
		if (options.devRedeem && ticket === "dev") {
			return { userId: "dev", email: "dev@local", token: DEV_TOKEN };
		}
		if (!options.serverSecret.trim()) {
			throw new TicketRedeemError("Missing server secret", 500, "server_secret_missing");
		}

		const url = `${base}/api/v1/agent/ws-ticket/${encodeURIComponent(ticket)}/redeem`;
		const signal = AbortSignal.timeout(timeoutMs);
		let response: Response;
		try {
			response = await send(url, {
				method: "POST",
				headers: {
					"content-type": "application/json",
					"X-EZC-Server-Secret": options.serverSecret,
				},
				signal,
			});
		} catch (error) {
			if (isTimeoutError(error, signal)) {
				throw new TicketRedeemError(`Ticket redeem timed out after ${timeoutMs}ms`, 504, "ticket_redeem_timeout");
			}
			const detail = error instanceof Error ? error.message : String(error);
			throw new TicketRedeemError(`Ticket redeem failed: ${detail}`, 502, "ticket_redeem_transport");
		}

		if (!response.ok) {
			const body = await response.text().catch(() => "");
			throw new TicketRedeemError(
				body.slice(0, 300) || `Ticket redeem HTTP ${response.status}`,
				response.status,
				"ticket_invalid",
			);
		}

		let raw: unknown;
		try {
			raw = await response.json();
		} catch (error) {
			if (isTimeoutError(error, signal)) {
				throw new TicketRedeemError(`Ticket redeem timed out after ${timeoutMs}ms`, 504, "ticket_redeem_timeout");
			}
			throw new TicketRedeemError("Invalid JSON in redeem response", 502, "ticket_redeem_malformed");
		}

		if (!isRecord(raw)) {
			throw new TicketRedeemError("Malformed redeem response", 502, "ticket_redeem_malformed");
		}
		const userId = parseUserId(raw.user_id);
		const email = parseNonEmptyString(raw.email);
		const token = parseNonEmptyString(raw.access_token);
		if (!userId || !email || !token) {
			throw new TicketRedeemError("Malformed redeem response", 502, "ticket_redeem_malformed");
		}
		return { userId, email, token };
	};
}
