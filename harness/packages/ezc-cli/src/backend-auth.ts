/**
 * Resolve an ezcross-ems backend JWT for forecast tools.
 *
 * EMS-specific (no omp counterpart): token from EZCROSS_TOKEN, or
 * email/password against POST /api/v1/auth/login.
 */

import type { FetchLike } from "@ezcross/ezc-ai";

export const DEFAULT_BACKEND_URL = "http://localhost:8000/api/v1";

export interface BackendAuthOptions {
	backendUrl: string;
	env?: Record<string, string | undefined>;
	fetch?: FetchLike;
}

/**
 * Prefer `EZCROSS_TOKEN`. Otherwise POST `{email,password}` to
 * `{backendUrl}/auth/login` using `EZCROSS_EMAIL` / `EZCROSS_PASSWORD`.
 */
export async function resolveBackendToken(options: BackendAuthOptions): Promise<string> {
	const env = options.env ?? process.env;
	const existing = env.EZCROSS_TOKEN?.trim();
	if (existing) return existing;

	const email = env.EZCROSS_EMAIL?.trim();
	const password = env.EZCROSS_PASSWORD;
	if (!email || !password) {
		throw new Error(
			"Backend auth missing: set EZCROSS_TOKEN, or EZCROSS_EMAIL and EZCROSS_PASSWORD for /api/v1/auth/login",
		);
	}

	const base = options.backendUrl.replace(/\/+$/, "");
	const send = options.fetch ?? ((input, init) => fetch(input, init));
	const response = await send(`${base}/auth/login`, {
		method: "POST",
		headers: { "content-type": "application/json" },
		body: JSON.stringify({ email, password }),
	});
	if (!response.ok) {
		const detail = await response.text().catch(() => "");
		throw new Error(`Backend login failed (${response.status}): ${detail.slice(0, 200) || response.statusText}`);
	}
	const body = (await response.json()) as { access_token?: string };
	if (!body.access_token) throw new Error("Backend login response missing access_token");
	return body.access_token;
}
