// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/types.ts (MIT, © Mario Zechner / Stencil Labs)
/**
 * Tool renderer contract.
 *
 * Every tool gets a renderer with two components:
 * - `Summary`: one-line inline header content (the chrome truncates it);
 * - `Body`: expanded detail view (omit when the summary says everything).
 *
 * `args`, `partialResult` and `result.details` arrive as untrusted JSON over the
 * wire: renderers parse them with zod and must tolerate partial or malformed
 * shapes (show an "invalid …" note, never throw).
 */
import type { ComponentType } from 'react'

interface ToolResultText {
  type: 'text'
  text: string
}

type ToolResultBlock = ToolResultText | { type: string }

export interface ToolResultLike {
  content: readonly ToolResultBlock[]
  details?: unknown
  isError?: boolean
}

/** pending = call seen, no result yet; run = executing; ok/err = settled. */
export type ToolStatus = 'pending' | 'run' | 'ok' | 'err'

/** Drill-down capabilities the drawer exposes to renderers. */
export interface ToolRenderHost {
  openRun?(runId: number): void
  openExperiment?(experimentId: number): void
}

export interface ToolRenderProps {
  /** Wire tool name. */
  name: string
  /** Tool-call arguments with the intent field stripped. */
  args: Record<string, unknown>
  /** Latest `tool_execution_update` payload while running. */
  partialResult?: unknown
  result?: ToolResultLike
  isError: boolean
  status: ToolStatus
  host?: ToolRenderHost
}

export interface ToolRenderer {
  /** Inline single-line header summary. Must not render block elements. */
  Summary: ComponentType<ToolRenderProps>
  /** Expanded body. */
  Body?: ComponentType<ToolRenderProps>
}
