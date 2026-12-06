/**
 * Pure, immutable history of agent-applied edits and approval-question helpers.
 *
 * Agent edits are tracked alongside the conversation so any mutating tool call
 * can be undone and redone in LIFO order with the same UX as user edits.
 */

export interface AgentEditRecord {
  readonly id: string
  readonly toolCallId: string
  readonly label: string
  readonly target: string
  readonly before: unknown
  readonly after: unknown
  readonly timestamp: number
  readonly undone: boolean
  readonly undoneAt: number | null
}

export interface AgentEditInput {
  id?: string
  toolCallId: string
  label: string
  target: string
  before: unknown
  after: unknown
  timestamp?: number
}

export type AgentEditHistory = readonly AgentEditRecord[]

export const EMPTY_EDIT_HISTORY: AgentEditHistory = Object.freeze([])

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const nonEmptyString = (value: unknown): string | null =>
  typeof value === 'string' && value.trim().length > 0 ? value.trim() : null

function humanizeToolName(toolName: string): string {
  const cleaned = toolName.replace(/[_-]+/g, ' ').trim()
  if (!cleaned) return 'Agent edit'
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1)
}

/**
 * Appends an edit record unless one with the same `id` or `toolCallId` already
 * exists (idempotent against replayed frames or duplicate toolResult/tool_end).
 */
export function recordAgentEdit(
  history: AgentEditHistory,
  input: AgentEditInput,
  now: () => number = Date.now,
): AgentEditHistory {
  const id = nonEmptyString(input.id) ?? `edit_${input.toolCallId}`
  if (history.some(item => item.id === id || item.toolCallId === input.toolCallId)) {
    return history
  }
  const record: AgentEditRecord = Object.freeze({
    id,
    toolCallId: input.toolCallId,
    label: nonEmptyString(input.label) ?? 'Agent edit',
    target: nonEmptyString(input.target) ?? input.toolCallId,
    before: input.before,
    after: input.after,
    timestamp: input.timestamp ?? now(),
    undone: false,
    undoneAt: null,
  })
  return Object.freeze([...history, record])
}

/** Marks an applied edit undone; returns the same reference if missing or already undone. */
export function undoAgentEdit(
  history: AgentEditHistory,
  id: string,
  now: () => number = Date.now,
): AgentEditHistory {
  const index = history.findIndex(item => item.id === id)
  if (index === -1 || history[index]!.undone) return history
  const updated: AgentEditRecord = Object.freeze({
    ...history[index]!,
    undone: true,
    undoneAt: now(),
  })
  return Object.freeze(history.map((item, i) => (i === index ? updated : item)))
}

/** Re-applies an undone edit; returns the same reference if missing or already applied. */
export function redoAgentEdit(history: AgentEditHistory, id: string): AgentEditHistory {
  const index = history.findIndex(item => item.id === id)
  if (index === -1 || !history[index]!.undone) return history
  const updated: AgentEditRecord = Object.freeze({
    ...history[index]!,
    undone: false,
    undoneAt: null,
  })
  return Object.freeze(history.map((item, i) => (i === index ? updated : item)))
}

/** Returns the most recently applied edit (LIFO stack top) eligible for Undo. */
export function latestUndoableEdit(history: AgentEditHistory): AgentEditRecord | null {
  for (let i = history.length - 1; i >= 0; i--) {
    const item = history[i]!
    if (!item.undone) return item
  }
  return null
}

/**
 * Returns the next edit eligible for Redo: the most recently undone edit
 * (highest `undoneAt`), breaking ties toward the earliest undone entry so
 * LIFO undos redo in forward application order.
 */
export function latestRedoableEdit(history: AgentEditHistory): AgentEditRecord | null {
  let candidate: AgentEditRecord | null = null
  for (const item of history) {
    if (!item.undone) continue
    if (!candidate) {
      candidate = item
      continue
    }
    const itemAt = item.undoneAt ?? -1
    const bestAt = candidate.undoneAt ?? -1
    if (itemAt > bestAt) {
      candidate = item
    }
  }
  return candidate
}

const REJECTED_OUTCOMES = new Set(['error', 'denied', 'cancelled', 'aborted', 'failed'])

function extractEditCandidate(value: unknown): Record<string, unknown> | null {
  if (!isRecord(value)) return null
  if (typeof value.outcome === 'string' && REJECTED_OUTCOMES.has(value.outcome.toLowerCase())) {
    return null
  }
  if (isRecord(value.edit)) return value.edit
  if (isRecord(value.data)) {
    if (isRecord(value.data.edit)) return value.data.edit
    if (nonEmptyString(value.data.target) && 'before' in value.data && 'after' in value.data) {
      return value.data
    }
  }
  if (nonEmptyString(value.target) && 'before' in value && 'after' in value) {
    return value
  }
  return null
}

/**
 * Extracts an undoable edit record from a completed mutating tool result
 * (`tool_execution_end.result` or `toolResult.details`). Returns `null` for
 * read-only or unsuccessful tool calls.
 */
export function extractAgentEditFromToolResult(
  toolCallId: string,
  toolName: string,
  payload: unknown,
  timestamp?: number,
): AgentEditInput | null {
  const candidate = extractEditCandidate(payload)
  if (!candidate) return null
  const target = nonEmptyString(candidate.target)
  if (!target || !('before' in candidate) || !('after' in candidate)) return null
  const id = nonEmptyString(candidate.id)
  const label = nonEmptyString(candidate.label) ?? humanizeToolName(toolName)
  return {
    ...(id ? { id } : {}),
    toolCallId,
    label,
    target,
    before: candidate.before,
    after: candidate.after,
    ...(timestamp !== undefined ? { timestamp } : {}),
  }
}

/* ── Approval-question detection ────────────────────────────────────── */

const APPROVAL_QUESTION_RE = /^Allow (.+?)\?(?:\s+Arguments:.*)?\s+Reply "approve" to run it or "deny" to block it\./i

/** True when a question string represents a blocking tool-approval gate from the host. */
export function isApprovalQuestion(question: string): boolean {
  return APPROVAL_QUESTION_RE.test(question.trim())
}

/** True when at least one pending question is a blocking approval request. */
export function hasPendingApprovals(questions: readonly string[] | null | undefined): boolean {
  return Boolean(questions?.some(isApprovalQuestion))
}

/** Extracts the tool / action name from an approval question for accessible labels. */
export function approvalTargetFromQuestion(question: string): string | null {
  const match = APPROVAL_QUESTION_RE.exec(question.trim())
  return match?.[1]?.trim() || null
}
