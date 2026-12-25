// Generated from harness/packages/ezc-wire/src/types.ts. Update with pnpm generate:agent-wire.
/**
 * Shared wire types for the ezcross-ems agent session protocol.
 *
 * Design adapted from oh-my-pi (omp) packages/wire — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-wire; no omp source copied verbatim.
 *
 * Dependency-free JSON shapes for host ↔ client transport (WebSocket / stdio).
 * Unknown frame/event variants should be skipped by consumers via a tolerant
 * `default:` branch after a successful decode of known tags.
 */
/**
 * Wire protocol version carried in `hello` / `welcome`.
 * Bump only when old hosts and clients must reject each other.
 *
 * - `1`: initial EMS session protocol (HostFrame/ClientFrame as defined here).
 * - `2`: `snapshot` + `approval-end` host frames, `new_session` client frame, stable
 *   `<sessionId>:<index>` message ids; `question-request` / `question-end` host frames and the
 *   `answer` client frame (`ask_user`). Added to 2 without a bump: no release has shipped proto 2 yet,
 *   host and drawer deploy together, and a client that predates them skips the unknown frames and
 *   shows no question card. `SessionState.signIn` with `sign_in`, and `SessionState.models` with `set_model`,
 *   joined it the same way.
 */
export const WIRE_PROTO = 2;
/** Parameter key used for intent tracing on tool args (omp INTENT_FIELD). */
export const INTENT_FIELD = "i";
