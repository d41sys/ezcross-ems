/**
 * Harness result envelope (docs/research/harness-architecture.md §7.1):
 * `{outcome, data, units, hint}` in `result.details`, plus the pure mapping
 * from tool status + outcome to the status glyph tone.
 */
import { z } from 'zod'
import type { AgentStatusTone } from '../agent-primitives'
import type { ToolResultLike, ToolStatus } from './types'

export const TOOL_OUTCOMES = ['ok', 'infeasible', 'not_found', 'refused', 'failed', 'not_better_than_baseline', 'blocked'] as const
export type ToolOutcome = (typeof TOOL_OUTCOMES)[number]

const EnvelopeSchema = z.object({ outcome: z.enum(TOOL_OUTCOMES), data: z.unknown().optional() })
/** Conversations saved before `not_found` and `refused` existed hold a refused request as `infeasible` with its HTTP status. */
const SavedRefusalSchema = z.object({ outcome: z.literal('infeasible'), data: z.object({ status: z.number() }) })
const DurationSchema = z.object({ duration_s: z.number().nonnegative() })
const PartialContentSchema = z.object({ content: z.array(z.object({ type: z.string() }).passthrough()) })

export function toolStatus(running: boolean, result: ToolResultLike | undefined): ToolStatus {
  if (result) return result.isError ? 'err' : 'ok'
  return running ? 'run' : 'pending'
}

export function toolOutcome(result: ToolResultLike | undefined): ToolOutcome | undefined {
  const saved = SavedRefusalSchema.safeParse(result?.details)
  if (saved.success) return saved.data.data.status === 404 ? 'not_found' : 'refused'
  const parsed = EnvelopeSchema.safeParse(result?.details)
  return parsed.success ? parsed.data.outcome : undefined
}

/** Envelope `data` when the details are an envelope, else the details themselves. */
export function envelopeData(result: ToolResultLike | undefined): unknown {
  const parsed = EnvelopeSchema.safeParse(result?.details)
  return parsed.success ? parsed.data.data : result?.details
}

export function toolDuration(result: ToolResultLike | undefined): number | undefined {
  const parsed = DurationSchema.safeParse(result?.details)
  return parsed.success ? parsed.data.duration_s : undefined
}

const OUTCOME_TONE: Record<ToolOutcome, AgentStatusTone> = {
  ok: 'done',
  blocked: 'warning',
  infeasible: 'warning',
  not_found: 'warning',
  refused: 'warning',
  failed: 'failed',
  not_better_than_baseline: 'warning',
}

export function toolTone(status: ToolStatus, outcome: ToolOutcome | undefined): AgentStatusTone {
  if (status === 'run') return 'active'
  if (status === 'pending') return 'pending'
  if (status === 'err') return 'failed'
  return outcome ? OUTCOME_TONE[outcome] : 'done'
}

const STATUS_LABEL: Record<ToolStatus, string> = { pending: 'Pending', run: 'Running', ok: 'Success', err: 'Failed' }

const OUTCOME_LABEL: Record<ToolOutcome, string> = {
  ok: 'Success',
  blocked: 'Blocked',
  infeasible: 'Infeasible',
  not_found: 'Not found',
  refused: 'Request refused',
  failed: 'Failed',
  not_better_than_baseline: 'Not better than baseline',
}

export function toolStatusLabel(status: ToolStatus, outcome: ToolOutcome | undefined): string {
  return status === 'ok' && outcome ? OUTCOME_LABEL[outcome] : STATUS_LABEL[status]
}

/** Outcomes the row calls out with a chip next to the summary. */
export function outcomeChip(status: ToolStatus, outcome: ToolOutcome | undefined): string | null {
  if (status !== 'ok' || !outcome || outcome === 'ok' || outcome === 'failed') return null
  return OUTCOME_LABEL[outcome].toLowerCase()
}

/** JSON for display, capped at 4 kB. */
export function safeStringify(value: unknown, limit = 4000): string {
  let str: string
  try {
    str = typeof value === 'string' ? value : (JSON.stringify(value, null, 2) ?? String(value))
  } catch {
    str = String(value)
  }
  return str.length > limit ? `${str.slice(0, limit)}\n... (truncated)` : str
}

/** Text of a result's `text` blocks. */
export function resultText(result: ToolResultLike | undefined): string {
  if (!result) return ''
  return result.content
    .filter((block): block is { type: 'text'; text: string } => block.type === 'text' && 'text' in block && typeof block.text === 'string')
    .map(block => block.text)
    .join('')
}

const PARTIAL_TAIL = 2048

/** Last 2 kB of a streaming partial: a string, an omp `{content}` partial, or JSON. */
export function partialTail(partial: unknown): string {
  if (partial === undefined || partial === null) return ''
  const blocks = PartialContentSchema.safeParse(partial)
  const text =
    typeof partial === 'string'
      ? partial
      : blocks.success
        ? resultText({ content: blocks.data.content })
        : safeStringify(partial, Number.POSITIVE_INFINITY)
  return text.length > PARTIAL_TAIL ? `…${text.slice(-PARTIAL_TAIL)}` : text
}
