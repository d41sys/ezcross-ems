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

export interface RedeemOptions {
	backendUrl: string;
	serverSecret: string;
	devRedeem: boolean;
	fetchImpl?: typeof fetch;
}

/**
 * Build the default redeem function.
 * - `EZC_DEV_REDEEM=1` accepts ticket `dev` → `dev@local` without calling the backend.
 * - Otherwise POSTs `${backendUrl}/api/v1/agent/ws-ticket/{ticket}/redeem`.
 */
export function createRedeemTicket(options: RedeemOptions): RedeemTicket {
	const base = options.backendUrl.replace(/\/+$/, "");
	const send = options.fetchImpl ?? fetch;

	return async (ticket: string): Promise<RedeemedIdentity> => {
		if (options.devRedeem && ticket === "dev") {
			return { userId: "dev", email: "dev@local", token: DEV_TOKEN };
		}
		if (!ticket) {
			throw new TicketRedeemError("Missing ticket", 400, "ticket_missing");
		}

		const url = `${base}/api/v1/agent/ws-ticket/${encodeURIComponent(ticket)}/redeem`;
		let response: Response;
		try {
			response = await send(url, {
				method: "POST",
				headers: {
					"content-type": "application/json",
					"X-EZC-Server-Secret": options.serverSecret,
				},
			});
		} catch (error) {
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

		const data = (await response.json()) as {
			user_id?: number | string;
			email?: string;
			access_token?: string;
		};
		if (data.user_id === undefined || typeof data.email !== "string" || typeof data.access_token !== "string") {
			throw new TicketRedeemError("Malformed redeem response", 502, "ticket_redeem_malformed");
		}
		return {
			userId: String(data.user_id),
			email: data.email,
			token: data.access_token,
		};
	};
}
