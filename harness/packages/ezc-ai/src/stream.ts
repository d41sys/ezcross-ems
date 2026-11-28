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
	const adapter = getCustomApi(model.api) ?? BUILTIN_ADAPTERS[model.api];
	if (!adapter) throw new Error(`No API provider registered for api "${model.api}"`);
	return adapter;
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
	// Self-hosted providers have no credential to look up (and no Keychain prompt to risk).
	if (options?.apiKey || isKeylessProvider(model.provider)) return start((options ?? {}) as TOptions);
	const outer = new AssistantMessageEventStreamImpl();
	void (async () => {
		try {
			authStorage ??= new AuthStorage();
			const apiKey = await authStorage.getApiKey(model.provider);
			for await (const event of start({ ...(options ?? {}), apiKey } as TOptions)) outer.push(event);
		} catch (error) {
			const failed: AssistantMessage = {
				role: "assistant",
				content: [],
				api: model.api,
				provider: model.provider,
				model: model.id,
				usage: emptyUsage(),
				stopReason: "error",
				errorMessage: error instanceof Error ? error.message : String(error),
				timestamp: Date.now(),
			};
			outer.push({ type: "error", reason: "error", error: failed });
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
