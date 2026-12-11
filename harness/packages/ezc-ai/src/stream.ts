/**
 * Provider-agnostic entry points: `stream`, `complete`, `streamSimple`, `completeSimple`.
 *
 * Design adapted from oh-my-pi (omp) packages/ai stream.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import { getCustomApi, type RegisteredCustomApi } from "./api-registry.ts";
import { AuthStorage } from "./auth-storage.ts";
import { isKeylessProvider } from "./env-api-key.ts";
import { streamAnthropic, streamSimpleAnthropic } from "./providers/anthropic.ts";
import { streamOpenAIChat, streamSimpleOpenAIChat } from "./providers/openai-chat.ts";
import {
	type AssistantMessage,
	type AssistantMessageEventStream,
	type Context,
	emptyUsage,
	type Model,
	type SimpleStreamOptions,
	type StreamOptions,
} from "./types.ts";
import { AssistantMessageEventStreamImpl } from "./utils/event-stream.ts";

const BUILTIN_ADAPTERS: Record<string, RegisteredCustomApi> = {
	"anthropic-messages": { stream: streamAnthropic, streamSimple: streamSimpleAnthropic },
	"openai-chat": { stream: streamOpenAIChat, streamSimple: streamSimpleOpenAIChat },
};

let authStorage: AuthStorage | undefined;

/** Credential store consulted when callers pass no `apiKey` (default: env → Keychain → auth.json). */
export function setAuthStorage(storage: AuthStorage | undefined): void {
	authStorage = storage;
}

function adapterFor(model: Model): RegisteredCustomApi {
	const builtin = Object.hasOwn(BUILTIN_ADAPTERS, model.api) ? BUILTIN_ADAPTERS[model.api] : undefined;
	const adapter = getCustomApi(model.api) ?? builtin;
	if (!adapter) throw new Error(`No API provider registered for api "${model.api}"`);
	return adapter;
}

function makeFailureMessage(
	model: Model,
	aborted: boolean,
	errorMessage: string,
): AssistantMessage {
	return {
		role: "assistant",
		content: [],
		api: model.api,
		provider: model.provider,
		model: model.id,
		usage: emptyUsage(),
		stopReason: aborted ? "aborted" : "error",
		errorMessage: aborted ? "Request was aborted" : errorMessage,
		timestamp: Date.now(),
	};
}

/** Await `promise`, settling early with rejection if `signal` aborts first. */
function raceWithAbort<T>(promise: Promise<T>, signal: AbortSignal | undefined): Promise<T> {
	if (!signal) return promise;
	if (signal.aborted) return Promise.reject(signal.reason ?? new Error("Request was aborted"));
	return new Promise<T>((resolve, reject) => {
		const onAbort = () => reject(signal.reason ?? new Error("Request was aborted"));
		signal.addEventListener("abort", onAbort, { once: true });
		promise.then(
			(value) => {
				signal.removeEventListener("abort", onAbort);
				resolve(value);
			},
			(err) => {
				signal.removeEventListener("abort", onAbort);
				reject(err);
			},
		);
	});
}

/**
 * Run `start` once the API key is known. The key lookup may spawn the Keychain
 * CLI, so the returned stream forwards the adapter's events after it resolves.
 */
function withResolvedKey<TOptions extends StreamOptions>(
	model: Model,
	options: TOptions | undefined,
	start: (options: TOptions) => AssistantMessageEventStream,
): AssistantMessageEventStream {
	const explicitKey = typeof options?.apiKey === "string" ? options.apiKey.trim() : "";
	if (explicitKey) {
		return start({ ...(options ?? {}), apiKey: explicitKey } as TOptions);
	}
	// Self-hosted providers have no credential to look up (and no Keychain prompt to risk).
	if (isKeylessProvider(model.provider)) {
		return start({ ...(options ?? {}), apiKey: undefined } as TOptions);
	}
	const outer = new AssistantMessageEventStreamImpl();
	const signal = options?.signal;
	void (async () => {
		try {
			if (signal?.aborted) {
				const abortedMsg = makeFailureMessage(model, true, "Request was aborted");
				outer.push({ type: "error", reason: "aborted", error: abortedMsg });
				return;
			}
			authStorage ??= new AuthStorage();
			const apiKey = await raceWithAbort(authStorage.getApiKey(model.provider), signal);
			if (signal?.aborted) {
				const abortedMsg = makeFailureMessage(model, true, "Request was aborted");
				outer.push({ type: "error", reason: "aborted", error: abortedMsg });
				return;
			}
			for await (const event of start({ ...(options ?? {}), apiKey } as TOptions)) outer.push(event);
			if (!outer.done) {
				const aborted = signal?.aborted === true;
				const failed = makeFailureMessage(model, aborted, "Stream ended without a final result");
				outer.push({ type: "error", reason: aborted ? "aborted" : "error", error: failed });
			}
		} catch (error) {
			const aborted = signal?.aborted === true;
			const failed = makeFailureMessage(
				model,
				aborted,
				error instanceof Error ? error.message : String(error),
			);
			outer.push({ type: "error", reason: aborted ? "aborted" : "error", error: failed });
		}
	})();
	return outer;
}

export function stream(model: Model, context: Context, options?: StreamOptions): AssistantMessageEventStream {
	const adapter = adapterFor(model);
	return withResolvedKey(model, options, (resolved) => adapter.stream(model, context, resolved));
}

export async function complete(model: Model, context: Context, options?: StreamOptions): Promise<AssistantMessage> {
	return stream(model, context, options).result();
}

export function streamSimple(
	model: Model,
	context: Context,
	options?: SimpleStreamOptions,
): AssistantMessageEventStream {
	const adapter = adapterFor(model);
	return withResolvedKey(model, options, (resolved) => adapter.streamSimple(model, context, resolved));
}

export async function completeSimple(
	model: Model,
	context: Context,
	options?: SimpleStreamOptions,
): Promise<AssistantMessage> {
	return streamSimple(model, context, options).result();
}
