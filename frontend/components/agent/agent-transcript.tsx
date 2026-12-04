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
  followTranscriptTail,
  pairToolCall,
  shouldShowJumpToLatest,
  sliceTranscriptWindow,
  transcriptWindowStart,
  updateTranscriptTailLock,
  type TailLock,
} from '@/lib/agent/transcript'
import { AgentChevron } from './agent-primitives'
import { AgentMarkdown, StreamingAgentMarkdown } from './agent-markdown'
import { ToolCallList, ToolView } from './tool-render/tool-view'
import { STREAM_CARET, healWithStreamCaret } from '@/lib/agent/heal-markdown'
import { RevealHandoffContext, useSmoothText, type RevealHandoff } from './use-smooth-text'

export { FileDiffCard } from './file-diff-card'

/*
 * Transcript grammar (OpenAI Codex app):
 * - user turns are right-aligned quiet bubbles; assistant turns are unboxed
 *   prose led by a status dot;
 * - while working, one status line ("Thinking…") sits at the end of the
 *   thread; free-form reasoning is never rendered (untrusted payload), only
 *   the sanitised summary behind a plain 'Thought for Xs' row;
 * - structured output (inputs, plan) renders as an `AgentBlock` cell:
 *   hairline frame, mono eyebrow header, optional footer.
 *
 * Motion: every expand/collapse uses the DS `Collapse` with `lazy` (body mounts
 * on first open) and `scrollIntoViewOnOpen` (opening a disclosure scrolls its
 * block into view inside the chat log); every chevron turns with the same timing.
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
    <ToolView
      key={block.id}
      name={block.name}
      args={paired.args}
      result={paired.result}
      running={paired.running || (!paired.result && pending)}
      partialResult={paired.active?.partialResult}
      intent={paired.active?.intent ?? block.intent}
    />
  )
}

function StopChip({ stopReason, errorMessage }: { stopReason?: StopReason; errorMessage?: string }) {
  if (!stopReason || (stopReason !== 'error' && stopReason !== 'aborted' && stopReason !== 'length')) return null
  const variant = stopReason === 'error' ? 'danger' : stopReason === 'aborted' ? 'warning' : 'neutral'
  return (
    <div className="flex flex-wrap items-center gap-2" data-slot="stop-chip">
      <Badge shape="pill" size="sm" variant={variant}>
        {stopReason}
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
          <Text as="p" variant="caption" tone="muted" leading="relaxed" className="mt-1.5 border-l border-(--border-subtle) pl-3">
            {summary}
          </Text>
        </Collapse>
      )}
    </div>
  )
}

function TurnDot({ tone }: { tone: 'accent' | 'danger' }) {
  return (
    <span
      aria-hidden="true"
      className={cn('mt-[9px] size-1.5 shrink-0 rounded-full', tone === 'danger' ? 'bg-(--danger-solid)' : 'bg-(--accent-text)')}
    />
  )
}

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
  const typing = pending || revealing
  const toolBlocks = message.content.filter((b): b is ToolCallContent => b.type === 'toolCall')
  const failed =
    !pending && (message.stopReason === 'error' || message.stopReason === 'aborted' || message.stopReason === 'length')
  const isError = message.stopReason === 'error' || Boolean(message.errorMessage)

  return (
    <div
      data-slot="agent-turn"
      data-role="assistant"
      role={isError && !pending ? 'alert' : undefined}
      className="flex w-full flex-col gap-1.5"
    >
      <ReasoningRow summary={reasoning?.summary} durationS={reasoning?.durationS} />
      {(text.length > 0 || pending) && (
        <div className="flex w-full gap-3">
          <TurnDot tone={isError && !pending ? 'danger' : 'accent'} />
          <div className="min-w-0 flex-1">
            {typing ? (
              <StreamingAgentMarkdown
                text={healWithStreamCaret(visible)}
                className={cn(visible.length === 0 && 'min-h-[1lh]', isError && 'text-(--danger-foreground)')}
              />
            ) : text.length > 0 ? (
              <AgentMarkdown text={text.replaceAll(STREAM_CARET, '')} className={cn(isError && 'text-(--danger-foreground)')} />
            ) : null}
          </div>
        </div>
      )}
      {toolBlocks.length > 0 && (
        <ToolCallList className="pl-4.5">
          {toolBlocks.map(block => toolViewFromCall(block, results, active, pending))}
        </ToolCallList>
      )}
      {failed && (
        <StopChip
          stopReason={message.stopReason}
          errorMessage={message.errorMessage && message.errorMessage !== text ? message.errorMessage : undefined}
        />
      )}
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

  if (model.role === 'user') {
    return (
      <div className="flex w-full justify-end" data-slot="agent-turn" data-role="user">
        <div className="max-w-[85%] rounded-xl bg-(--surface-subtle) px-3.5 py-2">
          <Text as="div" variant="body" tone="default" leading="relaxed" className="whitespace-pre-wrap">
            {model.content}
          </Text>
        </div>
      </div>
    )
  }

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
        <div className="flex w-full gap-3">
          <TurnDot tone={isError ? 'danger' : 'accent'} />
          <AgentMarkdown text={model.content} className={cn('min-w-0 flex-1', isError && 'text-(--danger-foreground)')} />
        </div>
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

const REASONING_STAGES = [
  'Reading active environment & run context',
  'Inspecting dispatch signals and constraints',
  'Synthesizing engineering analysis',
] as const

/**
 * Working / Model Reasoning block at the end of the thread (Claude / DeepSeek / OpenAI reasoning style):
 * shows a pulsing emerald indicator, shimmering "Reasoning…" header with live elapsed seconds,
 * and a calm vertical reasoning rail cycling through progressive analysis stages until tokens arrive.
 */
export function AgentThinking({ label = 'Reasoning' }: { label?: string }) {
  const [elapsedMs, setElapsedMs] = useState(0)

  useEffect(() => {
    const start = performance.now()
    const timer = window.setInterval(() => {
      setElapsedMs(performance.now() - start)
    }, 250)
    return () => window.clearInterval(timer)
  }, [])

  const stageIndex = Math.min(REASONING_STAGES.length - 1, Math.floor(elapsedMs / 1800))
  const seconds = (elapsedMs / 1000).toFixed(1)

  return (
    <div
      role="status"
      aria-label={`${label}…`}
      data-slot="agent-thinking"
      className="flex flex-col gap-2 py-1"
    >
      <div className="flex items-center gap-2.5">
        <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-(--accent-text) motion-safe:animate-pulse" />
        <Text
          as="span"
          variant="body"
          weight="medium"
          className="bg-[linear-gradient(90deg,var(--text-muted)_0%,var(--text-muted)_35%,var(--text-default)_50%,var(--text-muted)_65%,var(--text-muted)_100%)] bg-size-[200%_100%] bg-clip-text text-transparent motion-safe:animate-[shimmer_2.4s_linear_infinite] motion-reduce:bg-none motion-reduce:text-(--text-muted)"
        >
          {label}…
        </Text>
        <span className="text-[11px] tabular-nums text-(--text-muted)">{seconds}s</span>
      </div>
      <div className="ml-1 flex flex-col gap-1.5 border-l-2 border-(--interactive-selected-border) pl-3">
        {REASONING_STAGES.slice(0, stageIndex + 1).map((step, idx) => {
          const isCurrent = idx === stageIndex
          return (
            <div
              key={step}
              className={cn(
                'flex items-center gap-2 text-xs transition-opacity duration-300',
                isCurrent ? 'text-(--text-soft)' : 'text-(--text-muted)',
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  'size-1 shrink-0 rounded-full',
                  isCurrent ? 'bg-(--accent-text) motion-safe:animate-pulse' : 'bg-(--border-strong)',
                )}
              />
              <span>{step}</span>
            </div>
          )
        })}
      </div>
    </div>
  )
}

interface EntryRowProps {
  entry: AgentEntry
  results: ReadonlyMap<string, ToolResultMessage>
  active: ReadonlyMap<string, ActiveTool>
  reasoningSummaries: ReadonlyMap<string, ReasoningSummary>
}

function entryRowEqual(prev: EntryRowProps, next: EntryRowProps): boolean {
  if (prev.entry !== next.entry || prev.reasoningSummaries !== next.reasoningSummaries) return false
  const e = next.entry
  if (e.type !== 'message' || e.message.role !== 'assistant') return true
  for (const block of e.message.content) {
    if (block.type !== 'toolCall') continue
    if (prev.results.get(block.id) !== next.results.get(block.id)) return false
    if (prev.active.get(block.id) !== next.active.get(block.id)) return false
  }
  return true
}

const EntryRow = memo(function EntryRow({ entry, results, active, reasoningSummaries }: EntryRowProps): ReactNode {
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
    <div data-slot="agent-entry" data-kind="assistant">
      <AssistantBody message={msg} results={results} active={active} pending={false} reasoning={reasoning} />
    </div>
  )
}, entryRowEqual)

export interface AgentTranscriptProps {
  entries: readonly AgentEntry[]
  stream: AssistantMessage | null
  streamDone: boolean
  activeTools: ReadonlyMap<string, ActiveTool>
  working: boolean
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
 * Windowed transcript with tool pairing, stream ghost, tail lock, and Jump to latest.
 */
export function AgentTranscript({
  entries,
  stream,
  streamDone,
  activeTools,
  working,
  pendingPrompt,
  reasoningSummaries,
  after,
  className,
  contentClassName,
  'aria-label': ariaLabel = 'Agent conversation',
  'aria-busy': ariaBusy,
}: AgentTranscriptProps) {
  const [pinnedStart, setPinnedStart] = useState<number | null>(null)
  const [jumpVisible, setJumpVisible] = useState(false)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const [handoff] = useState<RevealHandoff>(() => ({ current: null }))
  const lockRef = useRef<TailLock>({ current: true })
  const prependRef = useRef<{ anchor: Element; offset: number } | null>(null)
  const baselineRef = useRef({ entryCount: entries.length, hadStream: stream !== null })

  const start = transcriptWindowStart(entries.length, pinnedStart)
  const visible = useMemo(() => sliceTranscriptWindow(entries, start), [entries, start])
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
    setPinnedStart(earlierWindowStart(start))
    lockRef.current.current = false
  }, [start])

  const jumpToLatest = useCallback(() => {
    const el = rootRef.current
    if (el === null) return
    setPinnedStart(null)
    followTranscriptTail(el, lockRef.current, true)
    setJumpVisible(false)
    baselineRef.current = { entryCount: entries.length, hadStream: stream !== null }
  }, [entries.length, stream])

  // Follow the tail while bottom-locked.
  useEffect(() => {
    const el = rootRef.current
    if (el !== null) followTranscriptTail(el, lockRef.current)
  }, [entries, stream, activeTools, working, after])

  // Keep the reader's content in place when earlier rows mount above it.
  useLayoutEffect(() => {
    const el = rootRef.current
    const before = prependRef.current
    if (el === null || before === null) return
    prependRef.current = null
    if (!before.anchor.isConnected) return
    el.scrollTop += before.anchor.getBoundingClientRect().top - el.getBoundingClientRect().top - before.offset
  }, [start])

  // Detect new content while unlocked → Jump to latest.
  useEffect(() => {
    const baseline = baselineRef.current
    const show = shouldShowJumpToLatest({
      following: lockRef.current.current,
      entryCount: entries.length,
      baselineEntryCount: baseline.entryCount,
      hasStream: stream !== null,
      baselineHadStream: baseline.hadStream,
    })
    setJumpVisible(show)
    if (lockRef.current.current) {
      baselineRef.current = { entryCount: entries.length, hadStream: stream !== null }
      setJumpVisible(false)
    }
  }, [entries.length, stream, working, activeTools])

  const onScroll = useCallback(() => {
    const el = rootRef.current
    if (el === null) return
    updateTranscriptTailLock(el, lockRef.current)
    const locked = lockRef.current.current
    if (locked) {
      if (pinnedStart !== null) setPinnedStart(null)
      setJumpVisible(false)
      baselineRef.current = { entryCount: entries.length, hadStream: stream !== null }
    } else if (pinnedStart === null) {
      setPinnedStart(start)
    }
  }, [entries.length, pinnedStart, start, stream])

  let lastUserText: string | null = null
  for (let i = entries.length - 1; i >= 0; i--) {
    const entry = entries[i]
    if (entry.type === 'message' && entry.message.role === 'user') {
      lastUserText = textFromContent(entry.message.content).trim()
      break
    }
  }
  const showPendingPrompt = Boolean(pendingPrompt && pendingPrompt.trim() && pendingPrompt.trim() !== lastUserText)

  const empty = entries.length === 0 && stream === null && !working && !after && !showPendingPrompt

  return (
    <RevealHandoffContext.Provider value={handoff}>
    <div className={cn('relative flex min-h-0 flex-1 flex-col', className)}>
      <div
        ref={rootRef}
        className="flex-1 overflow-y-auto"
        role="log"
        aria-label={ariaLabel}
        aria-busy={ariaBusy}
        onScroll={onScroll}
        data-slot="agent-transcript"
      >
        {empty ? null : (
          <div className={cn('flex flex-col gap-4 p-4', contentClassName)}>
            {start > 0 && (
              <div className="flex justify-center">
                <Button type="button" variant="ghost" size="sm" onClick={showEarlier} data-slot="show-earlier">
                  Show earlier
                </Button>
              </div>
            )}
            {visible.map(entry => (
              <EntryRow
                key={entry.id}
                entry={entry}
                results={results}
                active={activeTools}
                reasoningSummaries={reasoningSummaries}
              />
            ))}
            {stream !== null && (
              <div data-slot="agent-entry" data-kind="stream">
                <AssistantBody
                  message={stream}
                  results={results}
                  active={activeTools}
                  pending={!streamDone}
                  reasoning={stream.id ? reasoningSummaries.get(stream.id) : undefined}
                />
              </div>
            )}
            {tailTools.length > 0 && (
              <ToolCallList>
                {tailTools.map(tool => (
                  <ToolView
                    key={tool.toolCallId}
                    name={tool.toolName}
                    args={tool.args}
                    running
                    partialResult={tool.partialResult}
                    intent={tool.intent}
                  />
                ))}
              </ToolCallList>
            )}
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
            {showPendingPrompt && (
              <div data-slot="agent-entry" data-kind="user" className="flex justify-end">
                <div className="max-w-[85%] rounded-2xl border border-(--border-subtle) bg-(--surface-subtle) px-3.5 py-2 text-sm text-(--text-default)">
                  {pendingPrompt}
                </div>
              </div>
            )}
            {(working || showPendingPrompt) && stream === null && activeTools.size === 0 && <AgentThinking />}
            {after}
          </div>
        )}
      </div>
      {jumpVisible && (
        <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            className="pointer-events-auto shadow-float"
            onClick={jumpToLatest}
            data-slot="jump-to-latest"
          >
            Jump to latest
          </Button>
        </div>
      )}
    </div>
    </RevealHandoffContext.Provider>
  )
}
