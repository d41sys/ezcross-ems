/**
 * Resolve an ezcross-ems backend JWT for forecast tools.
 *
 * EMS-specific (no omp counterpart): token from EZCROSS_TOKEN, or
 * email/password against POST /api/v1/auth/login.
 */

import type { FetchLike } from "@ezcross/ezc-ai";

export const DEFAULT_BACKEND_URL = "http://localhost:8000/api/v1";
const DEFAULT_LOGIN_TIMEOUT_MS = 15_000;
const CONTROL_CHARS_RE = /[\x00-\x1f\x7f-\x9f]/;
const NON_PRINTABLE_ASCII_RE = /[^\x21-\x7e]/;
// VT500 non-backtracking escape stripper: 7-bit/8-bit OSC, DCS/SOS/PM/APC, CSI, and 2-char ESC.
export const ANSI_ESCAPE_RE =
	/(?:\x1b\]|\x9d)[^\x07\x1b\x90\x98\x9b-\x9f]*(?:\x07|\x1b\\|\x9c|(?=[\x1b\x90\x98\x9b\x9d\x9e\x9f])|$)|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x90\x98\x9b-\x9f]*(?:\x1b\\|\x9c|(?=[\x1b\x90\x98\x9b\x9d\x9e\x9f])|$)|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]/g;
const BASE64URL_RE = /^[A-Za-z0-9_-]+$/;

export interface BackendAuthOptions {
	backendUrl: string;
	env?: Record<string, string | undefined>;
	fetch?: FetchLike;
	signal?: AbortSignal;
	timeoutMs?: number;
	/** Clock override (ms since epoch) for deterministic JWT expiry checks. */
	now?: () => number;
}

/** Strip ANSI/OSC/CSI escape sequences and normalize control characters for single-line logs/errors. */
export function stripControlAndAnsi(text: string): string {
	return text
		.replace(ANSI_ESCAPE_RE, "")
		.replace(/[\r\n\t]+/g, " ")
		.replace(/[\x00-\x1f\x7f-\x9f]/g, "");
}

function escapeRegExp(literal: string): string {
	return literal.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function truncateSurrogateSafe(text: string, maxLen: number): string {
	if (text.length <= maxLen) return text;
	let end = maxLen;
	if (end > 0) {
		const code = text.charCodeAt(end - 1);
		if (code >= 0xd800 && code <= 0xdbff) end -= 1;
	}
	return text.slice(0, end);
}

/** Strip terminal escapes and redact credentials, JWTs, API keys, and URL passwords from error text. */
export function redactSensitiveText(text: string, secrets: readonly string[] = []): string {
	let out = text;
	for (const secret of secrets) {
		if (!secret || secret.length < 4) continue;
		const jsonEscaped = JSON.stringify(secret).slice(1, -1);
		if (jsonEscaped !== secret && jsonEscaped.length >= 4) {
			out = out.replace(new RegExp(escapeRegExp(jsonEscaped), "g"), "[REDACTED]");
		}
		out = out.replace(new RegExp(escapeRegExp(secret), "g"), "[REDACTED]");
	}
	out = stripControlAndAnsi(out);
	for (const secret of secrets) {
		if (!secret || secret.length < 4) continue;
		const stripped = stripControlAndAnsi(secret);
		if (stripped.length >= 4) {
			out = out.replace(new RegExp(escapeRegExp(stripped), "g"), "[REDACTED]");
		}
	}
	out = out
		.replace(/(https?:\/\/)[^@\s/]+@/gi, "$1[REDACTED]@")
		.replace(/\b(Bearer|Basic)\s+\S+/gi, "$1 [REDACTED]")
		.replace(/\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*/g, "[REDACTED]")
		.replace(
			/("(?:password|access_token|refresh_token|token|api_key|apiKey|secret|authorization)"\s*:\s*)"(?:\\.|[^"\\])*"/gi,
			'$1"[REDACTED]"',
		)
		.replace(/\b(password|access_token|refresh_token|api_key|secret)\s*=\s*\S+/gi, "$1=[REDACTED]")
		.replace(/\b(?:sk-ant-[A-Za-z0-9_-]{6,}|sk-(?:proj-)?[A-Za-z0-9_-]{8,})\b/g, "[REDACTED]");
	return out;
}

/**
 * Validate and normalize an HTTP(S) base URL.
 * Rejects non-http(s) schemes, embedded credentials, query/hash components, whitespace, and control chars.
 */
export function validateHttpBaseUrl(rawUrl: string, label = "Backend URL"): string {
	if (typeof rawUrl !== "string") {
		throw new Error(`${label} must be a valid http(s) URL`);
	}
	const trimmed = rawUrl.trim();
	if (!trimmed || CONTROL_CHARS_RE.test(trimmed) || /\s/.test(trimmed)) {
		throw new Error(`${label} is invalid: must be an http(s) URL without whitespace or control characters`);
	}
	let parsed: URL;
	try {
		parsed = new URL(trimmed);
	} catch {
		throw new Error(`${label} is not a valid URL: "${redactSensitiveText(trimmed)}"`);
	}
	if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
		throw new Error(`${label} must use http or https protocol (got "${stripControlAndAnsi(parsed.protocol)}")`);
	}
	if (!parsed.hostname) {
		throw new Error(`${label} must include a hostname`);
	}
	if (parsed.username || parsed.password) {
		throw new Error(`${label} must not contain embedded credentials`);
	}
	if (parsed.search || parsed.hash) {
		throw new Error(`${label} must not contain query parameters or fragments`);
	}
	const normalizedPath = parsed.pathname.replace(/\/+$/, "");
	return `${parsed.origin}${normalizedPath}`;
}

function decodeBase64UrlJsonObject(segment: string): Record<string, unknown> | undefined {
	if (!segment || !BASE64URL_RE.test(segment)) return undefined;
	try {
		const decoded = Buffer.from(segment, "base64url").toString("utf8");
		const parsed: unknown = JSON.parse(decoded);
		if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return undefined;
		return parsed as Record<string, unknown>;
	} catch {
		return undefined;
	}
}

/**
 * Validate a bearer token for safe HTTP header use, and validate JWT structure/expiry when JWT-shaped.
 * Never includes the raw token value in error messages.
 */
export function validateAuthToken(
	raw: unknown,
	options: { nowMs?: number; source?: string } = {},
): string {
	const source = options.source ?? "Backend token";
	if (typeof raw !== "string") {
		throw new Error(`${source} must be a non-empty string`);
	}
	const token = raw.trim();
	if (!token) {
		throw new Error(`${source} must not be empty`);
	}
	if (NON_PRINTABLE_ASCII_RE.test(token)) {
		throw new Error(`${source} must contain only printable ASCII (no whitespace or control characters)`);
	}

	const parts = token.split(".");
	if (parts.length === 2 && parts[0]?.startsWith("eyJ")) {
		throw new Error(`${source} is a malformed or truncated JWT`);
	}
	if (parts.length === 3) {
		const [headerSeg, payloadSeg, sigSeg] = parts as [string, string, string];
		const header = decodeBase64UrlJsonObject(headerSeg);
		if (!header && headerSeg.startsWith("eyJ")) {
			throw new Error(`${source} has a malformed JWT header`);
		}
		if (header) {
			if (!sigSeg || !BASE64URL_RE.test(sigSeg)) {
				throw new Error(`${source} has a malformed JWT signature`);
			}
			const payload = decodeBase64UrlJsonObject(payloadSeg);
			if (!payload) {
				throw new Error(`${source} has a malformed JWT payload`);
			}
			if (Object.hasOwn(payload, "exp") && payload.exp !== undefined) {
				if (typeof payload.exp !== "number" || !Number.isFinite(payload.exp)) {
					throw new Error(`${source} has a malformed JWT exp claim`);
				}
				const nowMs = options.nowMs ?? Date.now();
				if (payload.exp * 1000 <= nowMs) {
					throw new Error(`${source} is expired`);
				}
			}
			if (Object.hasOwn(payload, "nbf") && payload.nbf !== undefined) {
				if (typeof payload.nbf !== "number" || !Number.isFinite(payload.nbf)) {
					throw new Error(`${source} has a malformed JWT nbf claim`);
				}
			}
		}
	}

	return token;
}

/**
 * Prefer `EZCROSS_TOKEN`. Otherwise POST `{email,password}` to
 * `{backendUrl}/auth/login` using `EZCROSS_EMAIL` / `EZCROSS_PASSWORD`.
 */
export async function resolveBackendToken(options: BackendAuthOptions): Promise<string> {
	const base = validateHttpBaseUrl(options.backendUrl, "Backend URL");
	const env = options.env ?? process.env;
	const nowMs = (options.now ?? Date.now)();

	if (env.EZCROSS_TOKEN !== undefined && env.EZCROSS_TOKEN.trim() !== "") {
		return validateAuthToken(env.EZCROSS_TOKEN, { nowMs, source: "EZCROSS_TOKEN" });
	}

	const email = env.EZCROSS_EMAIL?.trim();
	const password = env.EZCROSS_PASSWORD;
	if (!email || !password) {
		throw new Error(
			"Backend auth missing: set EZCROSS_TOKEN, or EZCROSS_EMAIL and EZCROSS_PASSWORD for /api/v1/auth/login",
		);
	}
	if (CONTROL_CHARS_RE.test(email)) {
		throw new Error("Invalid EZCROSS_EMAIL: must not contain control characters");
	}

	const timeoutMs = options.timeoutMs ?? DEFAULT_LOGIN_TIMEOUT_MS;
	if (typeof timeoutMs !== "number" || !Number.isFinite(timeoutMs) || timeoutMs <= 0) {
		throw new Error("Backend login timeoutMs must be a positive finite number");
	}
	const timeout = AbortSignal.timeout(timeoutMs);
	const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;

	const throwIfAbortedOrTimedOut = (): void => {
		if (options.signal?.aborted) {
			throw new Error("Backend login aborted");
		}
		if (timeout.aborted) {
			throw new Error(`Backend login timed out after ${timeoutMs} ms`);
		}
	};

	const send = options.fetch ?? ((input, init) => fetch(input, init));
	let response: Response;
	try {
		response = await send(`${base}/auth/login`, {
			method: "POST",
			headers: { "content-type": "application/json" },
			body: JSON.stringify({ email, password }),
			redirect: "manual",
			signal,
		});
	} catch (error) {
		throwIfAbortedOrTimedOut();
		const msg = error instanceof Error ? error.message : String(error);
		throw new Error(`Backend login request failed: ${redactSensitiveText(msg, [password])}`);
	}

	if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400)) {
		throw new Error(`Backend login refused redirect (${response.status || "opaque"})`);
	}

	if (!response.ok) {
		let rawDetail = "";
		try {
			rawDetail = await response.text();
		} catch {
			throwIfAbortedOrTimedOut();
		}
		const detail = truncateSurrogateSafe(redactSensitiveText(rawDetail, [password]).trim(), 200);
		const statusText = stripControlAndAnsi(response.statusText || "").trim();
		throw new Error(`Backend login failed (${response.status}): ${detail || statusText || "request failed"}`);
	}

	let body: unknown;
	try {
		body = await response.json();
	} catch {
		throwIfAbortedOrTimedOut();
		throw new Error("Backend login returned invalid JSON response");
	}
	if (body === null || typeof body !== "object" || Array.isArray(body) || !Object.hasOwn(body, "access_token")) {
		throw new Error("Backend login response missing access_token");
	}
	const rawToken = (body as Record<string, unknown>).access_token;
	if (typeof rawToken !== "string" || !rawToken.trim()) {
		throw new Error("Backend login response missing access_token");
	}
	return validateAuthToken(rawToken, { nowMs, source: "Backend login access_token" });
}
