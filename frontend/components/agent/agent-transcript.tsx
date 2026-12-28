// Adapted from oh-my-pi collab-web packages/collab-web/src/components/transcript/Transcript.tsx (MIT, © Mario Zechner / Stencil Labs)
'use client'

import {
  memo,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { z } from 'zod'
import { Button, Badge, Collapse, Text } from '@/components/ui'
import { formatDuration } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type {
  ActiveTool,
  AgentEntry,
  AssistantMessage,
  StopReason,
  ToolCallContent,
  ToolResultMessage,
  UserMessage,
} from '@/lib/agent/frames'
import type { ReasoningSummary } from '@/lib/agent/store'
import {
  collectCommittedToolIds,
  collectTailTools,
  collectToolResults,
  collectUnpairedToolResults,
  earlierWindowStart,
  groupTranscript,
  pairToolCall,
  runOpener,
  sliceTranscriptWindow,
  transcriptWindowStart,
  type TranscriptNote,
  type TranscriptRun,
} from '@/lib/agent/transcript'
import { AgentChevron, AgentStatusGlyph } from './agent-primitives'
import { AgentMarkdown, preloadAnswerUi } from './agent-markdown'
import { AnswerActions } from './answer-actions'
import { AgentMotionContext, PENDING_MESSAGE, Rise, useSentFlight, type ArrivalLog } from './agent-motion'
import { ForecastResultCard } from './forecast-result-card'
import { forecastResults } from './tool-render/forecast-result'
import { ToolResultsContext } from './answer-ui/tool-results'
import { toolOutcome, toolStatus, toolTone } from './tool-render/outcome'
import { ToolCallList, ToolView } from './tool-render/tool-view'
import { RevealHandoffContext, useSmoothText, type RevealHandoff } from './use-smooth-text'
import { useTailFollow } from './use-tail-follow'

export { FileDiffCard } from './file-diff-card'

/*
 * Transcript grammar (OpenAI Codex app, thesysdev/openui):
 * - user turns are right-aligned ink bubbles; assistant turns are unboxed
 *   prose on the same left edge as their tool rows;
 * - everything the agent does after one message is a run. Its steps stay in view
 *   while it works and fold under "Worked for Xs" once it has answered; what the
 *   steps produced (a forecast) stands between them and the answer;
 * - while nothing else moves, one status line ("Working…") sits at the end of the
 *   run; free-form reasoning is never rendered (untrusted payload), only
 *   the sanitised summary behind a plain 'Thought for Xs' row;
 * - structured output (inputs, plan) renders as an `AgentBlock` card.
 *
 * Motion: see agent-motion.tsx for what arrives. Every expand/collapse uses the DS
 * `Collapse` with `lazy` (body mounts on first open) and `scrollIntoViewOnOpen`;
 * every chevron turns with the same timing.
 */

/** View model for one transcript turn (store entry or legacy AgentMessage fixture). */
export interface AgentTurnModel {
  id: string
  role: 'user' | 'assistant'
  content: string
  isError?: boolean
  stopReason?: StopReason
  errorMessage?: string
  reasoning_summary?: string | null
  reasoning_duration_s?: number | null
}

function textFromContent(content: UserMessage['content'] | AssistantMessage['content']): string {
  if (typeof content === 'string') return content
  return content
    .filter((block): block is { type: 'text'; text: string } => block.type === 'text')
    .map(block => block.text)
    .join('')
}

/** Unpaired results (EMS seed path) carry their call arguments in `details.arguments`. */
const DetailArgsSchema = z.object({ arguments: z.record(z.string(), z.unknown()) })

function toolViewFromCall(
  block: ToolCallContent,
  results: ReadonlyMap<string, ToolResultMessage>,
  active: ReadonlyMap<string, ActiveTool>,
  pending: boolean,
): ReactNode {
  const paired = pairToolCall(block, results, active)
  return (
    <Rise key={block.id} id={block.id}>
      <ToolView
        name={block.name}
        args={paired.args}
        result={paired.result}
        running={paired.running || (!paired.result && pending)}
        partialResult={paired.active?.partialResult}
        intent={paired.active?.intent ?? block.intent}
      />
    </Rise>
  )
}

const STOP_LABEL: Partial<Record<StopReason, string>> = {
  error: 'Failed',
  aborted: 'Stopped',
  length: 'Cut off at the length limit',
}

function StopChip({ stopReason, errorMessage }: { stopReason?: StopReason; errorMessage?: string }) {
  if (!stopReason || (stopReason !== 'error' && stopReason !== 'aborted' && stopReason !== 'length')) return null
  const variant = stopReason === 'error' ? 'danger' : stopReason === 'aborted' ? 'warning' : 'neutral'
  return (
    <div className="flex flex-wrap items-center gap-2" data-slot="stop-chip">
      <Badge shape="pill" size="sm" variant={variant}>
        {STOP_LABEL[stopReason]}
      </Badge>
      {errorMessage ? (
        <Text as="span" variant="caption" tone={stopReason === 'error' ? 'danger' : 'muted'}>
          {errorMessage}
        </Text>
      ) : null}
    </div>
  )
}

function ReasoningRow({ summary, durationS }: { summary?: string | null; durationS?: number | null }) {
  const [expanded, setExpanded] = useState(false)
  const reasoningId = useId()
  const durationText = typeof durationS === 'number' ? formatDuration(durationS) : null
  const hasReasoning = Boolean(summary || durationS)
  const canExpand = Boolean(summary)
  if (!hasReasoning) return null

  return (
    <div className="flex flex-col">
      <Button
        type="button"
        variant="bare"
        size="bare"
        onClick={() => setExpanded(prev => !prev)}
        disabled={!canExpand}
        aria-expanded={canExpand ? expanded : undefined}
        aria-controls={canExpand ? reasoningId : undefined}
        className="group w-fit gap-1 rounded-sm text-(--text-muted) hover:text-(--text-default) active:scale-100 disabled:opacity-100 [&_svg]:size-3"
      >
        <Text as="span" className="text-xs">
          {durationText ? `Thought for ${durationText}` : 'Thought'}
        </Text>
        {canExpand && <AgentChevron open={expanded} className="text-current" />}
      </Button>
      {canExpand && (
        <Collapse open={expanded} id={reasoningId} lazy scrollIntoViewOnOpen>
          <Text as="p" variant="caption" tone="soft" leading="relaxed" className="mt-1.5 rounded-md bg-(--surface-subtle) px-3 py-2">
            {summary}
          </Text>
        </Collapse>
      )}
    </div>
  )
}

/** Names the sender for screen readers; on screen the side of the thread does. */
function SenderHeading({ children }: { children: string }) {
  return (
    <Text as="h3" className="sr-only select-none">
      {children}
    </Text>
  )
}

/** Space above a paragraph of the agent; a step sits closer to the step before it. */
const PARAGRAPH = 'pt-2.5'

function AssistantBody({
  message,
  results,
  active,
  pending,
  reasoning,
}: {
  message: AssistantMessage
  results: ReadonlyMap<string, ToolResultMessage>
  active: ReadonlyMap<string, ActiveTool>
  pending: boolean
  reasoning?: ReasoningSummary | null
}) {
  const text = textFromContent(message.content)
  const { visible, revealing } = useSmoothText(text, pending)
  const toolBlocks = message.content.filter((b): b is ToolCallContent => b.type === 'toolCall')
  const failed =
    !pending && (message.stopReason === 'error' || message.stopReason === 'aborted' || message.stopReason === 'length')
  const isError = message.stopReason === 'error' || Boolean(message.errorMessage)

  return (
    <div
      data-slot="agent-turn"
      data-role="assistant"
      role={isError && !pending ? 'alert' : undefined}
      className="flex w-full flex-col"
    >
      {reasoning && (
        <div className={PARAGRAPH}>
          <ReasoningRow summary={reasoning.summary} durationS={reasoning.durationS} />
        </div>
      )}
      {visible.length > 0 && (
        <div className={cn('min-w-0', PARAGRAPH)}>
          <AgentMarkdown text={visible} streaming={pending || revealing} className={cn(isError && 'text-(--danger-foreground)')} />
        </div>
      )}
      {toolBlocks.length > 0 && (
        <ToolCallList className={cn(text.length > 0 ? 'pt-1.5' : 'pt-0.5')}>
          {toolBlocks.map(block => toolViewFromCall(block, results, active, pending))}
        </ToolCallList>
      )}
      {failed && (
        <div className={PARAGRAPH}>
          <StopChip
            stopReason={message.stopReason}
            errorMessage={message.errorMessage && message.errorMessage !== text ? message.errorMessage : undefined}
          />
        </div>
      )}
    </div>
  )
}

/** A message of the user: ink on paper turned round, with the corner that points at the composer drawn tight. */
function UserBubble({ id, text }: { id: string; text: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useSentFlight(ref, id, text.trim())
  return (
    <div className="relative flex w-full justify-end" data-slot="agent-turn" data-role="user">
      <SenderHeading>You said</SenderHeading>
      <div ref={ref} className="max-w-[85%] rounded-2xl rounded-br-[5px] bg-(--text-default) px-3.5 py-2">
        <Text as="div" variant="body" leading="relaxed" className="whitespace-pre-wrap wrap-anywhere text-(--surface-bg)">
          {text}
        </Text>
      </div>
    </div>
  )
}

/**
 * Accepts either the store turn model or a legacy {@link import('@/types/agent').AgentMessage}
 * fixture (stories/unit tests that still pass `message={messages[0]}`).
 */
export function AgentTurn({
  message,
  turn,
}: {
  message?: {
    id: number | string
    role: string
    content: string
    message_type?: string
    reasoning_summary?: string | null
    reasoning_duration_s?: number | null
  }
  turn?: AgentTurnModel
}) {
  const model: AgentTurnModel =
    turn ??
    ({
      id: String(message?.id ?? ''),
      role: message?.role === 'user' ? 'user' : 'assistant',
      content: message?.content ?? '',
      isError: message?.message_type === 'error',
      stopReason: message?.message_type === 'error' ? 'error' : undefined,
      errorMessage: message?.message_type === 'error' ? message.content : undefined,
      reasoning_summary: message?.reasoning_summary,
      reasoning_duration_s: message?.reasoning_duration_s,
    } satisfies AgentTurnModel)

  if (model.role === 'user') return <UserBubble id={model.id} text={model.content} />

  const isError = Boolean(model.isError || model.stopReason === 'error')
  const showStop =
    model.stopReason === 'error' || model.stopReason === 'aborted' || model.stopReason === 'length' || isError

  return (
    <div
      data-slot="agent-turn"
      data-role="assistant"
      role={isError ? 'alert' : undefined}
      className="flex w-full flex-col gap-1.5"
    >
      <ReasoningRow summary={model.reasoning_summary} durationS={model.reasoning_duration_s} />
      {model.content.length > 0 && (
        <AgentMarkdown text={model.content} className={cn(isError && 'text-(--danger-foreground)')} />
      )}
      {showStop && (
        <StopChip
          stopReason={model.stopReason ?? (isError ? 'error' : undefined)}
          errorMessage={
            model.errorMessage && model.errorMessage !== model.content ? model.errorMessage : undefined
          }
        />
      )}
    </div>
  )
}

/**
 * Working line at the end of the thread: what is known, and for how long. `quiet` while the answer is
 * being written: only its mark stays under the text, so a pause does not look like the end.
 */
export function AgentThinking({ label = 'Working', quiet = false }: { label?: string; quiet?: boolean }) {
  const [seconds, setSeconds] = useState(0)

  useEffect(() => {
    const start = performance.now()
    const timer = window.setInterval(() => setSeconds(Math.round((performance.now() - start) / 1000)), 1000)
    return () => window.clearInterval(timer)
  }, [])

  return (
    // The transcript announces the state of the run itself.
    <div role="status" aria-live="off" aria-label={`${label}…`} data-slot="agent-thinking" className="flex h-7 items-center gap-2">
      <AgentStatusGlyph tone="active" />
      {!quiet && (
        <Text as="span" size="sm" className="agent-shimmer">
          {label}…
        </Text>
      )}
      {!quiet && seconds > 0 && (
        <Text as="span" variant="caption" aria-hidden="true" className="tabular-nums">
          {formatDuration(seconds)}
        </Text>
      )}
    </div>
  )
}

interface EntryRowProps {
  entry: AgentEntry
  results: ReadonlyMap<string, ToolResultMessage>
  active: ReadonlyMap<string, ActiveTool>
  reasoningSummaries: ReadonlyMap<string, ReasoningSummary>
  /** The message is still being written. */
  pending?: boolean
}

function entryRowEqual(prev: EntryRowProps, next: EntryRowProps): boolean {
  if (prev.entry !== next.entry || prev.pending !== next.pending || prev.reasoningSummaries !== next.reasoningSummaries) return false
  const e = next.entry
  if (e.type !== 'message' || e.message.role !== 'assistant') return true
  for (const block of e.message.content) {
    if (block.type !== 'toolCall') continue
    if (prev.results.get(block.id) !== next.results.get(block.id)) return false
    if (prev.active.get(block.id) !== next.active.get(block.id)) return false
  }
  return true
}

const EntryRow = memo(function EntryRow({ entry, results, active, reasoningSummaries, pending = false }: EntryRowProps): ReactNode {
  if (entry.type === 'custom_message') {
    if (!entry.display) return null
    const text = typeof entry.content === 'string' ? entry.content : textFromContent(entry.content)
    return (
      <div data-slot="agent-entry" data-kind="custom" className="flex flex-col gap-1">
        <Badge shape="pill" size="sm" variant="neutral">
          {entry.customType}
        </Badge>
        {text ? <AgentMarkdown text={text} /> : null}
      </div>
    )
  }

  const msg = entry.message
  if (msg.role === 'toolResult') return null
  if (msg.role === 'user') {
    return (
      <div data-slot="agent-entry" data-kind="user">
        <AgentTurn
          turn={{
            id: msg.id ?? entry.id,
            role: 'user',
            content: textFromContent(msg.content),
          }}
        />
      </div>
    )
  }

  const reasoning = msg.id ? reasoningSummaries.get(msg.id) : undefined
  return (
    <div data-slot="agent-entry" data-kind={pending ? 'stream' : 'assistant'}>
      <AssistantBody message={msg} results={results} active={active} pending={pending} reasoning={reasoning} />
    </div>
  )
}, entryRowEqual)

interface RunViewProps {
  run: TranscriptRun
  results: ReadonlyMap<string, ToolResultMessage>
  active: ReadonlyMap<string, ActiveTool>
  reasoningSummaries: ReadonlyMap<string, ReasoningSummary>
  /** The message the agent is writing. */
  stream?: AssistantMessage | null
  streamDone?: boolean
  /** What else the agent is doing right now, under the steps it has finished. */
  tail?: ReactNode
  /** The agent is still at work on this run. */
  busy: boolean
}

/** The steps the agent took after one message, what they produced, and its answer. */
function RunView({ run, results, active, reasoningSummaries, stream, streamDone = false, tail, busy }: RunViewProps) {
  const [chosen, setChosen] = useState<boolean | null>(null)
  const stepsId = useId()
  const forecasts = useMemo(() => forecastResults(run.calls, results), [run, results])
  // Loose remarks without a tool call are part of the conversation, not work to fold away.
  const settled = run.answer !== null && run.calls.length > 0
  const open = !settled || chosen === true
  const failed = settled
    ? run.calls.filter(call => {
        const result = results.get(call.id)
        return result && toolTone(toolStatus(false, result), toolOutcome(result)) === 'failed'
      }).length
    : 0
  const row = (entry: AgentEntry, pending = false) => (
    <EntryRow
      key={entry.id}
      entry={entry}
      results={results}
      active={active}
      reasoningSummaries={reasoningSummaries}
      pending={pending}
    />
  )
  // One list under one key, so the row that was written becomes the answer: what is drawn in it, and
  // what the reader has marked, stays.
  const closing: ReactNode[] = []
  if (run.answer) closing.push(row(run.answer))
  if (stream && (!run.answer || stream.id !== run.answer.id)) {
    closing.push(row({ type: 'message', id: stream.id ?? 'stream', message: stream }, !streamDone))
  }

  const answer = run.answer?.type === 'message' ? run.answer.message : null
  const answerText = answer?.role === 'assistant' ? textFromContent(answer.content).trim() : ''

  return (
    <div data-slot="agent-run" className="relative flex flex-col empty:hidden">
      {(run.steps.length > 0 || closing.length > 0) && <SenderHeading>The agent replied</SenderHeading>}
      {settled && (
        <Rise id={`${run.id}-done`} className="pt-1">
          <Button
            type="button"
            variant="bare"
            size="bare"
            onClick={() => setChosen(!open)}
            aria-expanded={open}
            aria-controls={stepsId}
            className="-mx-1.5 h-7 w-fit justify-start gap-1.5 rounded-md px-1.5 text-sm font-normal text-(--text-muted) hover:bg-(--surface-hover) hover:text-(--text-default) active:scale-100 focus-visible:ring-inset focus-visible:ring-offset-0"
          >
            {[
              run.durationS === null ? 'Worked' : `Worked for ${formatDuration(run.durationS)}`,
              run.calls.length === 1 ? '1 step' : `${run.calls.length} steps`,
              failed > 0 && `${failed} failed`,
            ]
              .filter(Boolean)
              .join(' · ')}
            <AgentChevron open={open} className="size-3! text-current" />
          </Button>
        </Rise>
      )}
      {run.steps.length > 0 && (
        // The rows' hover box reaches 6px past the text; the clip of the fold must not cut it.
        <Collapse open={open} id={stepsId} lazy scrollIntoViewOnOpen={settled} className="-mx-1.5" innerClassName="px-1.5">
          {run.steps.map(entry => row(entry))}
        </Collapse>
      )}
      {forecasts.map(result => (
        <Rise key={result.experimentId} id={`forecast-${result.experimentId}`} className={PARAGRAPH}>
          <ForecastResultCard result={result} />
        </Rise>
      ))}
      {closing}
      {answerText !== '' && (
        // As high as the working line, whose place it takes.
        <Collapse open={!busy}>
          <div className="h-7.5 pt-0.5">{!busy && <AnswerActions text={answerText} />}</div>
        </Collapse>
      )}
      {tail}
    </div>
  )
}

interface Turn {
  id: string
  items: (TranscriptNote | TranscriptRun)[]
}

const isUserNote = (item: TranscriptNote | TranscriptRun): boolean =>
  item.kind === 'note' && item.entry.type === 'message' && item.entry.message.role === 'user'

/** One turn per message of the user: the message and all that follows from it. */
function groupTurns(items: readonly (TranscriptNote | TranscriptRun)[]): Turn[] {
  const turns: Turn[] = []
  for (const item of items) {
    const turn = turns.at(-1)
    if (turn && !isUserNote(item)) turn.items.push(item)
    else turns.push({ id: item.kind === 'note' ? item.entry.id : item.id, items: [item] })
  }
  return turns
}

/**
 * The turn that was asked here gets the height of the pane, so the question goes to the top and the
 * answer is written into the empty room under it: until it has filled the pane, nothing scrolls
 * (ChatGPT, Claude).
 */
const TURN_ROOM = 'min-h-[calc(100cqh-1.75rem)]'

const TURN = 'flex flex-col gap-3 not-first:pt-3'

export interface AgentTranscriptProps {
  entries: readonly AgentEntry[]
  stream: AssistantMessage | null
  streamDone: boolean
  activeTools: ReadonlyMap<string, ActiveTool>
  working: boolean
  /** A question to the user is open: the run is busy, but the agent is not the one at work. */
  waitsForUser?: boolean
  /** Optimistic user prompt shown while a newly launched conversation is being created. */
  pendingPrompt?: string | null
  reasoningSummaries: ReadonlyMap<string, ReasoningSummary>
  /** EMS pins (questions, cards, plan, run) rendered after the tail. */
  after?: ReactNode
  className?: string
  contentClassName?: string
  'aria-label'?: string
  'aria-busy'?: boolean
}

/**
 * Windowed transcript with tool pairing, stream ghost, tail follow, and Jump to latest.
 */
export function AgentTranscript({
  entries,
  stream,
  streamDone,
  activeTools,
  working,
  waitsForUser = false,
  pendingPrompt,
  reasoningSummaries,
  after,
  className,
  contentClassName,
  'aria-label': ariaLabel = 'Agent conversation',
  'aria-busy': ariaBusy,
}: AgentTranscriptProps) {
  const [pinnedStart, setPinnedStart] = useState<number | null>(null)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const contentRef = useRef<HTMLDivElement | null>(null)
  const { following, onScroll, toEnd, release } = useTailFollow(rootRef, contentRef)
  const [handoff] = useState<RevealHandoff>(() => ({ current: null }))
  // What is on screen when the thread opens has already happened.
  const [log] = useState<ArrivalLog>(() => {
    const seen = new Set([...collectCommittedToolIds(entries), ...activeTools.keys()])
    for (const entry of entries) {
      seen.add(entry.id)
      if (entry.type === 'message' && entry.message.id) seen.add(entry.message.id)
    }
    const past = collectToolResults(entries)
    for (const item of groupTranscript(entries)) {
      if (item.kind === 'note') continue
      if (item.answer) seen.add(`${item.id}-done`)
      for (const forecast of forecastResults(item.calls, past)) seen.add(`forecast-${forecast.experimentId}`)
    }
    return { seen, flight: null }
  })
  const prependRef = useRef<{ anchor: Element; offset: number } | null>(null)

  // Rows leave at the top only while the end is followed; the reader's rows stay.
  if (following ? pinnedStart !== null : pinnedStart === null) {
    setPinnedStart(following ? null : transcriptWindowStart(entries.length, null))
  }
  const start = transcriptWindowStart(entries.length, pinnedStart)
  const visible = useMemo(() => sliceTranscriptWindow(entries, start), [entries, start])
  const turns = useMemo(() => groupTurns(groupTranscript(visible, runOpener(entries, start))), [entries, visible, start])
  const results = useMemo(() => collectToolResults(visible), [visible])
  const committedToolIds = useMemo(() => collectCommittedToolIds(entries), [entries])
  const tailTools = useMemo(
    () => collectTailTools(activeTools, committedToolIds, stream),
    [activeTools, committedToolIds, stream],
  )
  const unpairedTools = useMemo(
    () => collectUnpairedToolResults(visible, committedToolIds),
    [visible, committedToolIds],
  )

  const showEarlier = useCallback(() => {
    const el = rootRef.current
    if (el === null || start === 0 || prependRef.current !== null) return
    const top = el.getBoundingClientRect().top
    for (const row of el.querySelectorAll('[data-slot=agent-entry]')) {
      const rect = row.getBoundingClientRect()
      if (rect.bottom <= top) continue
      prependRef.current = { anchor: row, offset: rect.top - top }
      break
    }
    release()
    setPinnedStart(earlierWindowStart(start))
  }, [start, release])

  // Keep the reader's content in place when earlier rows mount above it.
  useLayoutEffect(() => {
    const el = rootRef.current
    const before = prependRef.current
    if (el === null || before === null) return
    prependRef.current = null
    if (!before.anchor.isConnected) return
    el.scrollTop += before.anchor.getBoundingClientRect().top - el.getBoundingClientRect().top - before.offset
  }, [start])

  let lastUserText: string | null = null
  for (let i = entries.length - 1; i >= 0; i--) {
    const entry = entries[i]
    if (entry.type === 'message' && entry.message.role === 'user') {
      lastUserText = textFromContent(entry.message.content).trim()
      break
    }
  }
  const showPendingPrompt = Boolean(pendingPrompt && pendingPrompt.trim() && pendingPrompt.trim() !== lastUserText)

  useEffect(() => {
    if (working) preloadAnswerUi()
  }, [working])

  // A question just asked is always brought into view, also when the reader was further up.
  useEffect(() => {
    if (showPendingPrompt) toEnd()
  }, [showPendingPrompt, toEnd])

  const live = working || showPendingPrompt
  const motion = useMemo(() => ({ live, log }), [live, log])
  const thinking = live && !waitsForUser && activeTools.size === 0
  const writing = stream !== null && textFromContent(stream.content).trim() !== ''
  const lastTurn = turns.at(-1)?.id
  // Screen readers hear how the run stands, never the words as they stream in (ChatGPT, Claude).
  const [ran, setRan] = useState(live)
  if (live && !ran) setRan(true)
  const lastEntry = entries.at(-1)
  const stopReason = lastEntry?.type === 'message' && lastEntry.message.role === 'assistant' ? lastEntry.message.stopReason : undefined
  const announcement = !ran
    ? ''
    : live
      ? waitsForUser
        ? 'The agent has a question for you'
        : writing
          ? 'The agent is writing'
          : 'The agent is working'
      : stopReason === 'error'
        ? 'The answer failed'
        : stopReason === 'aborted'
          ? 'The answer was stopped'
          : 'The answer is complete'
  const [roomFor, setRoomFor] = useState<string | undefined>(undefined)
  if (live && !showPendingPrompt && roomFor !== lastTurn) setRoomFor(lastTurn)

  const tail = (
    <>
      {tailTools.length > 0 && (
        <ToolCallList className="pt-0.5">
          {tailTools.map(tool => (
            <Rise key={tool.toolCallId} id={tool.toolCallId}>
              <ToolView name={tool.toolName} args={tool.args} running partialResult={tool.partialResult} intent={tool.intent} />
            </Rise>
          ))}
        </ToolCallList>
      )}
      <Collapse open={thinking && !showPendingPrompt}>
        <div className="h-7.5 pt-0.5">{thinking && !showPendingPrompt && <AgentThinking quiet={writing} />}</div>
      </Collapse>
    </>
  )

  const ending = (
    <>
      {unpairedTools.length > 0 && (
        <ToolCallList>
          {unpairedTools.map(message => {
            const detailArgs = DetailArgsSchema.safeParse(message.details)
            return (
              <ToolView
                key={message.toolCallId}
                name={message.toolName}
                args={detailArgs.success ? detailArgs.data.arguments : undefined}
                result={message}
              />
            )
          })}
        </ToolCallList>
      )}
      {after}
    </>
  )

  return (
    <AgentMotionContext.Provider value={motion}>
    <RevealHandoffContext.Provider value={handoff}>
    <ToolResultsContext.Provider value={results}>
    <div className={cn('@container-size relative flex min-h-0 flex-1 flex-col', className)}>
      <div
        ref={rootRef}
        className={cn(
          'flex-1 overflow-y-auto mask-[linear-gradient(to_bottom,transparent,#000_12px,#000_calc(100%-12px),transparent)]',
          // The browser would jump to keep the last row in place where the view has to glide.
          following && '[overflow-anchor:none]',
        )}
        role="log"
        aria-live="off"
        aria-label={ariaLabel}
        aria-busy={ariaBusy}
        onScroll={onScroll}
        data-slot="agent-transcript"
      >
        <div ref={contentRef} className={cn('flex flex-col gap-3 px-4 pt-3 pb-4', contentClassName)}>
          {start > 0 && (
            <div className="flex justify-center">
              <Button type="button" variant="ghost" size="sm" onClick={showEarlier} data-slot="show-earlier">
                Show earlier
              </Button>
            </div>
          )}
          {turns.map(turn => (
            <div key={turn.id} className={cn(TURN, turn.id === roomFor && TURN_ROOM)}>
              {turn.items.map(item =>
                item.kind === 'note' ? (
                  <EntryRow
                    key={item.entry.id}
                    entry={item.entry}
                    results={results}
                    active={activeTools}
                    reasoningSummaries={reasoningSummaries}
                  />
                ) : (
                  <RunView
                    key={item.id}
                    run={item}
                    results={results}
                    active={activeTools}
                    reasoningSummaries={reasoningSummaries}
                    {...(turn.id === lastTurn && item === turn.items.at(-1) ? { stream, streamDone, tail } : null)}
                    busy={live && turn.id === lastTurn}
                  />
                ),
              )}
              {turn.id === lastTurn && !showPendingPrompt && ending}
            </div>
          ))}
          {showPendingPrompt && (
            <div className={cn(TURN, TURN_ROOM)}>
              <div data-slot="agent-entry" data-kind="user">
                <UserBubble id={PENDING_MESSAGE} text={pendingPrompt ?? ''} />
              </div>
              {thinking && <AgentThinking />}
              {ending}
            </div>
          )}
        </div>
      </div>
      <Text as="div" role="status" className="sr-only">
        {announcement}
      </Text>
      {!following && (
        <div className="agent-rise pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="pointer-events-auto rounded-full bg-(--surface-bg) hover:bg-(--surface-subtle)"
            onClick={toEnd}
            data-slot="jump-to-latest"
          >
            Jump to latest
          </Button>
        </div>
      )}
    </div>
    </ToolResultsContext.Provider>
    </RevealHandoffContext.Provider>
    </AgentMotionContext.Provider>
  )
}
