/**
 * Retry policy shared by the HTTP provider adapters.
 *
 * Design adapted from oh-my-pi (omp) packages/ai provider clients (SDK retry
 * semantics and fetchWithRetry) — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

/** Seconds/ms hint from `retry-after-ms` / `retry-after`, else exponential 0.5s → 8s with jitter; capped. */
export function retryDelayMs(attempt: number, headers: Headers | undefined, cap: number): number {
	const fromMs = Number.parseFloat(headers?.get("retry-after-ms") ?? "");
	const fromSeconds = Number.parseFloat(headers?.get("retry-after") ?? "") * 1000;
	const hinted =
		Number.isFinite(fromMs) && fromMs >= 0
			? fromMs
			: Number.isFinite(fromSeconds) && fromSeconds >= 0
				? fromSeconds
				: undefined;
	const backoff = Math.min(500 * 2 ** attempt, 8000) * (1 - Math.random() * 0.25);
	return Math.max(0, Math.min(hinted ?? backoff, cap));
}

/** Abortable sleep: rejects with the signal's reason as soon as it fires. */
export function sleep(ms: number, signal: AbortSignal | undefined): Promise<void> {
	const { promise, resolve, reject } = Promise.withResolvers<void>();
	if (signal?.aborted) {
		reject(signal.reason);
		return promise;
	}
	const onAbort = () => {
		clearTimeout(timer);
		reject(signal?.reason);
	};
	const timer = setTimeout(() => {
		signal?.removeEventListener("abort", onAbort);
		resolve();
	}, ms);
	signal?.addEventListener("abort", onAbort, { once: true });
	return promise;
}

/** 408/409/429/5xx are transient; an `x-should-retry` header overrides the status. */
export function isRetryableStatus(response: Response): boolean {
	const override = response.headers.get("x-should-retry");
	if (override === "true" || override === "false") return override === "true";
	return response.status === 408 || response.status === 409 || response.status === 429 || response.status >= 500;
}
