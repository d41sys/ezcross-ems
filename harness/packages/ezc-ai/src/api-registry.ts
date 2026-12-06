/**
 * Registry of streaming adapters keyed by `Model.api`.
 *
 * Design adapted from oh-my-pi (omp) packages/ai api-registry.ts — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-ai; no omp source copied verbatim.
 */

import type { Api, AssistantMessageEventStream, Context, Model, SimpleStreamOptions, StreamOptions } from "./types.ts";

/** API ids served by adapters shipped in this package; extensions may not claim them. */
export const BUILTIN_APIS: Readonly<Record<Api, true>> = Object.freeze({
	"anthropic-messages": true,
	"openai-chat": true,
});

export type CustomStreamFn = (model: Model, context: Context, options?: StreamOptions) => AssistantMessageEventStream;
export type CustomStreamSimpleFn = (
	model: Model,
	context: Context,
	options?: SimpleStreamOptions,
) => AssistantMessageEventStream;

export interface RegisteredCustomApi {
	stream: CustomStreamFn;
	streamSimple: CustomStreamSimpleFn;
	sourceId?: string;
}

const customApis = new Map<Api, Readonly<RegisteredCustomApi>>();

export function registerCustomApi(
	api: Api,
	streamSimple: CustomStreamSimpleFn,
	sourceId?: string,
	stream?: CustomStreamFn,
): void {
	if (typeof api !== "string" || api.trim() === "") {
		throw new Error("Cannot register custom API: api name must be a non-empty string.");
	}
	if (Object.hasOwn(BUILTIN_APIS, api)) {
		throw new Error(`Cannot register custom API "${api}": the name is reserved for a built-in adapter.`);
	}
	const entry: RegisteredCustomApi = {
		streamSimple,
		// Without a dedicated full-options entry, the simple entry serves both.
		stream: stream ?? ((m, ctx, opts) => streamSimple(m, ctx, opts as SimpleStreamOptions)),
		sourceId,
	};
	customApis.set(api, Object.freeze(entry));
}

export function getCustomApi(api: Api): RegisteredCustomApi | undefined {
	const entry = customApis.get(api);
	return entry ? { ...entry } : undefined;
}

export function unregisterCustomApis(sourceId: string): void {
	for (const [api, entry] of customApis) {
		if (entry.sourceId === sourceId) customApis.delete(api);
	}
}

export function clearCustomApis(): void {
	customApis.clear();
}
