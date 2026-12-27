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

/** A user message, or a note of the host. */
export interface TranscriptNote {
  kind: 'note'
  entry: AgentEntry
}

/** What the agent did after one message: the steps it took, then its answer. */
export interface TranscriptRun {
  kind: 'run'
  /** Stable from before the first step to after the answer. */
  id: string
  steps: AgentEntry[]
  /** Tool calls within `steps`. */
  calls: ToolCallContent[]
  /** The closing message: text without tool calls. `null` while the agent works, or when it stopped before one. */
  answer: AgentEntry | null
  /** From the message to the answer; `null` when either time is missing. */
  durationS: number | null
}

/** The entry that opened the run in progress at `index`, so a run keeps its id when the window cuts it. */
export function runOpener(entries: readonly AgentEntry[], index: number): AgentEntry | null {
  for (let i = index - 1; i >= 0; i--) {
    const entry = entries[i]!
    if (entry.type !== 'message' || entry.message.role === 'user') return entry
  }
  return null
}

const messageTime = (entry: AgentEntry | null): number | null =>
  entry?.type === 'message' && entry.message.timestamp > 0 ? entry.message.timestamp : null

/**
 * Splits a thread into notes and runs. The last item is always a run, empty until the agent starts,
 * so that what it does next has a place that does not move.
 */
export function groupTranscript(
  entries: readonly AgentEntry[],
  before: AgentEntry | null = null,
): (TranscriptNote | TranscriptRun)[] {
  const out: (TranscriptNote | TranscriptRun)[] = []
  let opener = before
  let steps: AgentEntry[] = []

  const close = () => {
    const last = steps.at(-1)
    const closing =
      last?.type === 'message' &&
      last.message.role === 'assistant' &&
      last.message.content.some(block => block.type === 'text' && block.text.trim() !== '') &&
      !last.message.content.some(block => block.type === 'toolCall')
    const answer = closing ? last : null
    const taken = answer ? steps.slice(0, -1) : steps
    const from = messageTime(opener)
    const to = messageTime(answer)
    out.push({
      kind: 'run',
      id: `run-${opener?.id ?? 'start'}`,
      steps: taken,
      calls: taken.flatMap(entry =>
        entry.type === 'message' && entry.message.role === 'assistant'
          ? entry.message.content.filter((block): block is ToolCallContent => block.type === 'toolCall')
          : [],
      ),
      answer,
      durationS: from !== null && to !== null && to > from ? (to - from) / 1000 : null,
    })
    steps = []
  }

  for (const entry of entries) {
    if (entry.type === 'message' && entry.message.role === 'toolResult') continue
    if (entry.type === 'message' && entry.message.role === 'assistant') {
      steps.push(entry)
      continue
    }
    if (steps.length > 0) close()
    out.push({ kind: 'note', entry })
    opener = entry
  }
  close()
  return out
}
