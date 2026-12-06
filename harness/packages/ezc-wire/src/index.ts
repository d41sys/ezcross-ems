/**
 * @ezcross/ezc-wire — JSON session protocol for ezcross-ems agents.
 *
 * Design adapted from oh-my-pi (omp) packages/wire — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-wire; no omp source copied verbatim.
 */

export * from "./types.ts";
export {
	WireDecodeError,
	encodeFrame,
	decodeFrame,
	decodeHostFrame,
	decodeClientFrame,
	tryDecodeFrame,
	tryDecodeHostFrame,
	tryDecodeClientFrame,
	isHostFrameTag,
	isClientFrameTag,
	type DecodeErrorCode,
	type DecodeResult,
} from "./codec.ts";
export {
	DEFAULT_MAX_CARRY_BYTES,
	NdjsonDecoder,
	encodeNdjsonLine,
	decodeNdjsonBuffer,
	type NdjsonDecoderOptions,
} from "./stream.ts";
