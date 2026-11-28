// Adapted from oh-my-pi collab-web packages/collab-web/src/components/transcript/Transcript.tsx (MIT, © Mario Zechner / Stencil Labs)
/**
 * Pure transcript helpers: tail-lock geometry, 100-row windowing, and
 * toolCall ↔ toolResult / activeTools pairing.
 */

import type {
  ActiveTool,
  AgentEntry,
  AssistantMessage,
  ToolCallContent,
  ToolResultMessage,
} from './frames'

/** Rows mounted at the tail; older rows mount a window at a time from the top. */
export const TRANSCRIPT_WINDOW = 100

/** Distance from the bottom (px) that keeps auto-follow armed. */
export const TAIL_LOCK_PX = 40

export interface ScrollGeometry {
  scrollHeight: number
  scrollTop: number
  clientHeight: number
}

export interface TailLock {
  current: boolean
}

/** True when the viewport sits within `thresholdPx` of the scroll bottom. */
export function isNearBottom(element: ScrollGeometry, thresholdPx = TAIL_LOCK_PX): boolean {
  return element.scrollHeight - element.scrollTop - element.clientHeight <= thresholdPx
}

/** Scroll to the tail while locked; `force` re-arms the lock (e.g. Jump to latest). */
export function followTranscriptTail(
  element: { scrollTop: number; scrollHeight: number },
  lock: TailLock,
  force = false,
): void {
  if (force) lock.current = true
  if (lock.current) element.scrollTop = element.scrollHeight
}

/** Re-derive the lock from current scroll geometry. */
export function updateTranscriptTailLock(element: ScrollGeometry, lock: TailLock): void {
  lock.current = isNearBottom(element)
}

/**
 * First index of the mounted window.
 * `pinnedStart === null` follows the tail; a number pins the first mounted entry
 * so appended rows never unmount content above the reader.
 */
export function transcriptWindowStart(
  entryCount: number,
  pinnedStart: number | null,
  windowSize = TRANSCRIPT_WINDOW,
): number {
  const tailStart = Math.max(0, entryCount - windowSize)
  if (pinnedStart === null) return tailStart
  return Math.min(pinnedStart, tailStart)
}

/** Slice of entries currently mounted. */
export function sliceTranscriptWindow<T>(entries: readonly T[], start: number): readonly T[] {
  return entries.slice(start)
}

/** Next pinned start when the reader loads one earlier window. */
export function earlierWindowStart(start: number, windowSize = TRANSCRIPT_WINDOW): number {
  return Math.max(0, start - windowSize)
}

/** toolCallId → toolResult for the given entries (visible window only is enough). */
export function collectToolResults(entries: readonly AgentEntry[]): Map<string, ToolResultMessage> {
  const map = new Map<string, ToolResultMessage>()
  for (const entry of entries) {
    if (entry.type === 'message' && entry.message.role === 'toolResult') {
      map.set(entry.message.toolCallId, entry.message)
    }
  }
  return map
}

/** toolCall ids already present as committed assistant blocks. */
export function collectCommittedToolIds(entries: readonly AgentEntry[]): Set<string> {
  const ids = new Set<string>()
  for (const entry of entries) {
    if (entry.type !== 'message' || entry.message.role !== 'assistant') continue
    for (const block of entry.message.content) {
      if (block.type === 'toolCall') ids.add(block.id)
    }
  }
  return ids
}

/**
 * Active tools not already represented as toolCall blocks in committed rows
 * or the stream ghost.
 */
export function collectTailTools(
  activeTools: ReadonlyMap<string, ActiveTool>,
  committedToolIds: ReadonlySet<string>,
  stream: AssistantMessage | null,
): ActiveTool[] {
  const tail: ActiveTool[] = []
  for (const tool of activeTools.values()) {
    if (committedToolIds.has(tool.toolCallId)) continue
    if (stream?.content.some(block => block.type === 'toolCall' && block.id === tool.toolCallId)) continue
    tail.push(tool)
  }
  return tail
}

/** Pair a toolCall block with its result and/or live active tool. */
export function pairToolCall(
  block: ToolCallContent,
  results: ReadonlyMap<string, ToolResultMessage>,
  active: ReadonlyMap<string, ActiveTool>,
): {
  result: ToolResultMessage | undefined
  active: ActiveTool | undefined
  args: Record<string, unknown>
  running: boolean
} {
  const act = active.get(block.id)
  const result = results.get(block.id)
  const rawArgs = act?.args ?? block.arguments
  const args =
    rawArgs && typeof rawArgs === 'object' && !Array.isArray(rawArgs)
      ? (rawArgs as Record<string, unknown>)
      : block.arguments
  return {
    result,
    active: act,
    args,
    running: !result && act !== undefined,
  }
}

/** Show Jump-to-latest when the reader is unlocked and the tail advanced. */
export function shouldShowJumpToLatest(opts: {
  following: boolean
  entryCount: number
  baselineEntryCount: number
  hasStream: boolean
  baselineHadStream: boolean
}): boolean {
  if (opts.following) return false
  if (opts.entryCount > opts.baselineEntryCount) return true
  if (opts.hasStream && !opts.baselineHadStream) return true
  return false
}

/**
 * toolResult messages whose toolCallId is not present as a toolCall block in
 * the session (EMS seed path emits results without the call block).
 */
export function collectUnpairedToolResults(
  entries: readonly AgentEntry[],
  committedToolIds: ReadonlySet<string>,
): ToolResultMessage[] {
  const out: ToolResultMessage[] = []
  for (const entry of entries) {
    if (entry.type !== 'message' || entry.message.role !== 'toolResult') continue
    if (committedToolIds.has(entry.message.toolCallId)) continue
    out.push(entry.message)
  }
  return out
}
