'use client'

import { useEffect, useState, useSyncExternalStore } from 'react'
import {
  ArchiveWorkbenchIcon,
  Button,
  CloseWorkbenchIcon,
  Collapse,
  ConfirmDialog,
  HistoryWorkbenchIcon,
  MaximizeWorkbenchIcon,
  NewChatWorkbenchIcon,
  SidePanelWorkbenchIcon,
  SlidingHighlight,
  Spinner,
  Text,
  ThreadMessageIcon,
  ToggleGroup,
  TrashWorkbenchIcon,
  UnarchiveWorkbenchIcon,
} from '@/components/ui'
import { useAgentEditHistory, useAgentStore } from '@/lib/agent/use-agent-store'
import { deleteConversation, listConversations, updateConversation } from '@/lib/api/agent'
import { getEnvironments } from '@/lib/api/environments'
import { getAlgorithms, getEngines, getKpis, type ServiceType } from '@/lib/api/experiments'
import { formatRelativeTime } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { AgentConversation, ConversationState, InputCard } from '@/types/agent'
import { AGENT_PROMPT_SUGGESTIONS, AgentComposer } from './agent-composer'
import { AgentEditsCard } from './agent-edits-card'
import { useAgent } from './agent-provider'
import { AGENT_MOTION, AgentStatusGlyph, type AgentStatusTone } from './agent-primitives'
import { AgentTranscript, FileDiffCard } from './agent-transcript'
import { AgentsPanel } from './agents-panel'
import { ModelSignInCard } from './model-sign-in-card'
import { PlanReviewCard } from './plan-review-card'
import { QuestionsCard } from './questions-card'
import { RunProgressCard } from './run-progress-card'
import { StructuredInputCards, type InputFieldOptions } from './structured-input-cards'

/** `collecting` is where every conversation starts, so the header does not name it. */
const STATE_META: Partial<Record<ConversationState, { label: string; tone: AgentStatusTone }>> = {
  planning: { label: 'Planning', tone: 'active' },
  running: { label: 'Running', tone: 'active' },
  completed: { label: 'Completed', tone: 'done' },
  failed: { label: 'Failed', tone: 'failed' },
  cancelled: { label: 'Cancelled', tone: 'idle' },
  archived: { label: 'Archived', tone: 'idle' },
}

const ENVIRONMENT_FIELDS = ['environment_id', 'environment']

/**
 * Options for editable input cards, loaded from the same registries the
 * experiment wizard uses: environments, algorithms of every engine for the
 * chosen service, and the KPI registry. Fields whose lookup fails keep free
 * text editing.
 */
function useInputFieldOptions(cards: readonly InputCard[], token: string | null): InputFieldOptions {
  const [options, setOptions] = useState<InputFieldOptions>({})
  const fields = new Set(cards.map(c => c.field))
  const serviceValue = cards.find(c => c.field === 'service')?.value
  const service: ServiceType | null = serviceValue === 'forecasting' || serviceValue === 'optimisation' ? serviceValue : null
  const envField = ENVIRONMENT_FIELDS.find(f => fields.has(f)) ?? null
  const hasAlgorithms = fields.has('algorithm_ids')
  const hasKpis = fields.has('kpi_ids')

  useEffect(() => {
    if (!token) return
    let cancelled = false
    const next: InputFieldOptions = {}
    const loads: Promise<unknown>[] = []
    if (envField) {
      loads.push(
        getEnvironments(token).then(envs => {
          next[envField] = envs.map(env => ({ value: String(env.id), label: env.name }))
        }),
      )
    }
    if (hasAlgorithms && service) {
      loads.push(
        getEngines(token)
          .then(engines => Promise.all(engines.map(engine => getAlgorithms(engine.id, service, token))))
          .then(lists => {
            const seen = new Map<string, string>()
            for (const algorithm of lists.flat()) if (!seen.has(algorithm.id)) seen.set(algorithm.id, algorithm.name)
            next.algorithm_ids = [...seen].map(([value, label]) => ({ value, label }))
          }),
      )
    }
    if (hasKpis && service) {
      loads.push(
        getKpis(service).then(kpis => {
          next.kpi_ids = kpis.map(kpi => ({ value: kpi.id, label: kpi.label }))
        }),
      )
    }
    // A failed lookup only drops that field's options (it stays free text).
    void Promise.allSettled(loads).then(() => {
      if (!cancelled) setOptions(next)
    })
    return () => {
      cancelled = true
    }
  }, [token, envField, hasAlgorithms, hasKpis, service])

  return options
}

/**
 * Docked, non-modal agent panel.
 * On desktop (`lg+`), lives inside the shell's 2-track CSS Grid so open/close and Side panel ↔ Full view
 * interpolate smoothly in lockstep with the workspace pane (zero layout jump or blank gap).
 * On narrow screens (`< lg`), glides in from the right edge as an overlay sheet.
 */
export function AgentDrawer() {
  const { isOpen, fullView, expanded } = useAgent()
  const [mounted, setMounted] = useState(isOpen)
  if (isOpen && !mounted) setMounted(true)

  useEffect(() => {
    if (isOpen || !mounted) return
    const timer = window.setTimeout(() => setMounted(false), 320)
    return () => window.clearTimeout(timer)
  }, [isOpen, mounted])

  return (
    <div
      data-slot="agent-pane"
      role={isOpen ? 'dialog' : undefined}
      aria-label={isOpen ? 'AI Agent' : undefined}
      aria-hidden={!isOpen || undefined}
      inert={!isOpen}
      data-full-view={isOpen && fullView ? 'true' : undefined}
      className={cn(
        'fixed inset-y-0 right-0 z-50 flex min-h-0 flex-col overflow-hidden bg-(--surface-bg)',
        'transition-[transform,opacity,border-color] duration-[280ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
        'lg:static lg:z-auto lg:min-w-0 lg:w-auto lg:max-w-none lg:translate-x-0 lg:rounded-xl lg:border',
        AGENT_MOTION,
        // Narrow viewport overlay slide vs desktop grid-track glide
        isOpen
          ? cn(
              'translate-x-0 border-l border-(--border-default) opacity-100',
              fullView ? 'w-full max-w-none' : expanded ? 'w-full max-w-[720px]' : 'w-full max-w-[440px]',
            )
          : 'pointer-events-none w-full max-w-[440px] translate-x-full border-transparent opacity-0 lg:opacity-0',
      )}
    >
      {mounted ? <AgentPanel fullView={fullView} /> : null}
    </div>
  )
}

/** Reading column of full view, shared by the transcript and everything docked under it. */
const FULL_VIEW_COLUMN = 'mx-auto w-full max-w-3xl px-6'

const WIDE = '(min-width: 1024px)'
const isWide = () => window.matchMedia?.(WIDE).matches ?? false
function onWideChange(notify: () => void) {
  const query = window.matchMedia?.(WIDE)
  query?.addEventListener('change', notify)
  return () => query?.removeEventListener('change', notify)
}

function PromptSuggestions({ onPick }: { onPick: (prompt: string) => void }) {
  return (
    <div className="relative isolate">
      <SlidingHighlight items="[data-slot=button]" className="rounded-md bg-(--surface-hover)" />
      <ul className="flex flex-col" aria-label="Suggested prompts">
        {AGENT_PROMPT_SUGGESTIONS.map(suggestion => (
          <li key={suggestion}>
            <Button
              type="button"
              variant="bare"
              size="bare"
              onClick={() => onPick(suggestion)}
              title={suggestion}
              className="flex h-8 w-full justify-start rounded-md px-3 font-normal text-(--text-soft) hover:text-(--text-default) active:scale-100"
            >
              <Text as="span" variant="inherit" truncate>
                {suggestion}
              </Text>
            </Button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function AgentPanel({ fullView }: { fullView: boolean }) {
  const {
    token,
    close,
    exitFullView,
    toggleFullView,
    pendingPrompt,
    pending,
    setDraft,
    newConversation,
    loadConversation,
    answer,
    approvePlan,
    cancelRun,
    updateInput,
    signInToModel,
    hasPendingApproval,
    pendingEditId,
    editError,
    clearEditError,
    canUndoEdits,
    canRedoEdits,
    undoEdit,
    redoEdit,
  } = useAgent()

  const conversation = useAgentStore(s => s.conversation)
  const entries = useAgentStore(s => s.entries)
  const stream = useAgentStore(s => s.stream)
  const streamDone = useAgentStore(s => s.streamDone)
  const cards = useAgentStore(s => s.cards)
  const plan = useAgentStore(s => s.plan)
  const run = useAgentStore(s => s.run)
  const questions = useAgentStore(s => s.questions)
  const questionChoices = useAgentStore(s => s.questionChoices)
  const specialists = useAgentStore(s => s.specialists)
  const reasoningSummaries = useAgentStore(s => s.reasoningSummaries)
  const activeTools = useAgentStore(s => s.activeTools)
  const working = useAgentStore(s => s.working)
  const modelSignIn = useAgentStore(s => s.modelSignIn)
  const editHistory = useAgentEditHistory()
  const fieldOptions = useInputFieldOptions(cards, token)
  const wide = useSyncExternalStore(onWideChange, isWide, () => false)
  /** Full view has room for the conversations beside the chat, open until the person closes them. */
  const sideList = fullView && wide
  const [showThreads, setShowThreads] = useState(false)
  const [sideListClosed, setSideListClosed] = useState(false)
  const threadsOpen = sideList ? !sideListClosed : showThreads
  const [threadFilter, setThreadFilter] = useState<'active' | 'archived'>('active')
  const [conversations, setConversations] = useState<AgentConversation[]>([])
  const [loadingThreads, setLoadingThreads] = useState(false)
  const [mutatingThreadId, setMutatingThreadId] = useState<number | null>(null)
  const [threadError, setThreadError] = useState<string | null>(null)
  const [pendingDeleteConversation, setPendingDeleteConversation] = useState<AgentConversation | null>(null)

  const hasTurns =
    entries.some(e => e.type === 'message' && e.message.role !== 'toolResult') || stream !== null

  useEffect(() => {
    if (!threadsOpen || !token) return
    let cancelled = false
    ;(async () => {
      await Promise.resolve()
      if (cancelled) return
      setLoadingThreads(true)
      setThreadError(null)
      try {
        const list = await listConversations(token, { includeArchived: true })
        if (!cancelled) setConversations(list)
      } catch {
        if (!cancelled) setThreadError('Could not load past conversations.')
      } finally {
        if (!cancelled) setLoadingThreads(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [threadsOpen, token, conversation?.id, conversation?.title])

  const activeConversations = conversations.filter(c => c.state !== 'archived')
  const archivedConversations = conversations.filter(c => c.state === 'archived')
  const visibleConversations = threadFilter === 'archived' ? archivedConversations : activeConversations

  const handleArchiveToggle = async (conv: AgentConversation) => {
    if (!token || mutatingThreadId !== null) return
    const nextArchived = conv.state !== 'archived'
    setMutatingThreadId(conv.id)
    setThreadError(null)
    try {
      const updated = await updateConversation(conv.id, { archived: nextArchived }, token)
      setConversations(prev => prev.map(item => (item.id === conv.id ? updated : item)))
      if (nextArchived && conversation?.id === conv.id) {
        await newConversation()
      }
    } catch {
      setThreadError(nextArchived ? 'Could not archive conversation.' : 'Could not restore conversation.')
    } finally {
      setMutatingThreadId(null)
    }
  }

  const handleDeleteConversation = async (conv: AgentConversation) => {
    if (!token || mutatingThreadId !== null) return
    setMutatingThreadId(conv.id)
    setThreadError(null)
    try {
      await deleteConversation(conv.id, token)
      setConversations(prev => prev.filter(item => item.id !== conv.id))
      setPendingDeleteConversation(null)
      if (conversation?.id === conv.id) {
        await newConversation()
      }
    } catch {
      setThreadError('Could not delete conversation.')
    } finally {
      setMutatingThreadId(null)
    }
  }

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || pendingDeleteConversation !== null) return
      if (e.key === 'Escape') {
        close()
        return
      }
      if (!(e.metaKey || e.ctrlKey) || e.altKey) return
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return
      }
      const key = e.key.toLowerCase()
      if (key === 'z' && !e.shiftKey) {
        if (canUndoEdits && editHistory.some(item => !item.undone) && !hasPendingApproval) {
          e.preventDefault()
          void undoEdit()
        }
      } else if ((key === 'z' && e.shiftKey) || (key === 'y' && !e.metaKey)) {
        if (canRedoEdits && editHistory.some(item => item.undone) && !hasPendingApproval) {
          e.preventDefault()
          void redoEdit()
        }
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [canRedoEdits, canUndoEdits, close, editHistory, hasPendingApproval, pendingDeleteConversation, redoEdit, undoEdit])

  const state = conversation ? STATE_META[conversation.state] : undefined
  // A loaded conversation can hold inputs, a plan, edits or a run before any message (seeded, or created by API).
  const hasState =
    cards.length > 0 ||
    plan !== null ||
    run !== null ||
    (questions?.length ?? 0) > 0 ||
    specialists.length > 0 ||
    editHistory.length > 0
  const isEmpty = !hasTurns && !hasState && !pending && !working && !pendingPrompt

  const startNewChat = () => {
    void newConversation()
    setShowThreads(false)
  }

  const after = !isEmpty ? (
    <>
      {questions && questions.length > 0 && (
        <QuestionsCard
          key={questions.join('\n')}
          questions={questions}
          choices={questionChoices}
          onSubmit={async pairs => {
            if (!(await answer(pairs))) throw new Error('Answers not sent')
          }}
        />
      )}

      {cards.length > 0 && (
        <StructuredInputCards
          cards={[...cards]}
          fieldOptions={fieldOptions}
          onCardUpdate={(field, value) => void updateInput(field, value)}
        />
      )}

      {plan?.diff && (
        <FileDiffCard
          filePath={`Plan v${plan.version}`}
          additions={plan.diff_additions ?? 0}
          deletions={plan.diff_deletions ?? 0}
          diff={plan.diff}
        />
      )}

      {plan && <PlanReviewCard plan={plan} cards={[...cards]} onApprove={() => void approvePlan()} />}

      {specialists.length > 0 && (
        <AgentsPanel
          agents={specialists}
          defaultExpanded={working || run?.status === 'running'}
          onCancel={() => void cancelRun()}
        />
      )}
      {run && <RunProgressCard run={run} onCancel={() => void cancelRun()} />}
    </>
  ) : null

  const history = (
    <section
      aria-label="Conversation history"
      className={cn(
        'flex flex-col gap-2.5 border-(--border-subtle) py-3',
        sideList ? 'w-64 shrink-0 border-r px-3' : 'max-h-[320px] border-b px-4',
      )}
    >
      <ToggleGroup
        size="sm"
        equalWidth
        className="w-full"
        aria-label="Filter conversations"
        value={threadFilter}
        onChange={(next) => setThreadFilter(next as 'active' | 'archived')}
        options={[
          {
            value: 'active',
            label: activeConversations.length > 0 ? `Active (${activeConversations.length})` : 'Active',
          },
          {
            value: 'archived',
            label: archivedConversations.length > 0 ? `Archived (${archivedConversations.length})` : 'Archived',
          },
        ]}
      />

      {threadError && (
        <div
          role="alert"
          className="rounded-md border border-(--danger-border) bg-(--danger-surface) px-2.5 py-1.5 text-xs text-(--danger-foreground)"
        >
          {threadError}
        </div>
      )}

      <div className="relative isolate -mx-2 min-h-0 flex-1 overflow-y-auto">
        <SlidingHighlight items="[data-slot=conversation-row]" className="rounded-[6px] bg-(--surface-hover)" />
        {loadingThreads && conversations.length === 0 ? (
          <div className="flex justify-center py-4">
            <Spinner size="sm" ariaLabel="Loading conversations" />
          </div>
        ) : visibleConversations.length === 0 ? (
          <Text as="p" variant="caption" align="center" className="py-3">
            {threadFilter === 'archived' ? 'No archived conversations.' : 'No past conversations found.'}
          </Text>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {visibleConversations.map(conv => {
              const isActive = conversation?.id === conv.id
              const isArchived = conv.state === 'archived'
              const busy = mutatingThreadId === conv.id
              return (
                <li
                  key={conv.id}
                  data-slot="conversation-row"
                  className={cn(
                    'group/row relative flex h-8 items-center rounded-[6px]',
                    isActive && 'bg-(--surface-hover)',
                  )}
                >
                  <Button
                    type="button"
                    variant="bare"
                    size="bare"
                    aria-current={isActive || undefined}
                    onClick={() => {
                      void loadConversation(conv.id)
                      if (!sideList) setShowThreads(false)
                    }}
                    className={cn(
                      'flex h-full min-w-0 flex-1 items-center justify-between gap-3 rounded-[6px] px-2 font-normal text-(--text-soft) hover:text-(--text-default)',
                      isActive && 'text-(--text-default)',
                    )}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <ThreadMessageIcon className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
                      <Text as="span" className="text-xs" truncate>
                        {conv.title}
                      </Text>
                    </span>
                    <Text
                      as="span"
                      size="2xs"
                      mono
                      tone="muted"
                      className="shrink-0 transition-opacity duration-150 group-focus-within/row:opacity-0 group-hover/row:opacity-0 [@media(hover:none)]:hidden"
                    >
                      {formatRelativeTime(conv.created_at)}
                    </Text>
                  </Button>

                  <div className="pointer-events-none absolute right-1.5 z-10 flex items-center gap-0.5 opacity-0 transition-opacity duration-150 group-focus-within/row:pointer-events-auto group-focus-within/row:opacity-100 group-hover/row:pointer-events-auto group-hover/row:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      disabled={busy}
                      aria-label={isArchived ? `Restore ${conv.title}` : `Archive ${conv.title}`}
                      title={isArchived ? 'Restore conversation' : 'Archive conversation'}
                      onClick={(e) => {
                        e.stopPropagation()
                        void handleArchiveToggle(conv)
                      }}
                      className="size-6 rounded-[5px] text-(--text-muted) hover:bg-(--surface-bg) hover:text-(--text-default) [&_svg]:size-3.5"
                    >
                      {isArchived ? (
                        <UnarchiveWorkbenchIcon aria-hidden="true" />
                      ) : (
                        <ArchiveWorkbenchIcon aria-hidden="true" />
                      )}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      disabled={busy}
                      aria-label={`Delete ${conv.title}`}
                      title="Delete conversation"
                      onClick={(e) => {
                        e.stopPropagation()
                        setPendingDeleteConversation(conv)
                      }}
                      className="size-6 rounded-[5px] text-(--text-muted) hover:bg-(--danger-surface) hover:text-(--danger-foreground) [&_svg]:size-3.5"
                    >
                      <TrashWorkbenchIcon aria-hidden="true" />
                    </Button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </section>
  )

  return (
    <div className="flex h-full min-h-0 min-w-[300px] flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-(--border-subtle) px-4">
        <Text as="h2" variant="body" weight="medium" truncate title={conversation?.title} className="min-w-0">
          {conversation?.title || 'Agent'}
        </Text>

        {state && (
          <div className="flex shrink-0 items-center gap-1.5">
            <AgentStatusGlyph tone={state.tone} />
            <Text as="span" variant="caption">
              {state.label}
            </Text>
          </div>
        )}

        <div className="-mr-1.5 ml-auto flex shrink-0 items-center gap-0.5">
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={fullView ? exitFullView : toggleFullView}
            aria-label={fullView ? 'Dock as side panel' : 'Open full view'}
            title={fullView ? 'Dock as side panel' : 'Open full view'}
          >
            {fullView ? <SidePanelWorkbenchIcon aria-hidden="true" /> : <MaximizeWorkbenchIcon aria-hidden="true" />}
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => (sideList ? setSideListClosed(threadsOpen) : setShowThreads(!threadsOpen))}
            aria-label="Conversation history"
            aria-expanded={threadsOpen}
            title="Conversation history"
            className={cn(threadsOpen && 'bg-(--surface-hover) text-(--text-default)')}
          >
            <HistoryWorkbenchIcon aria-hidden="true" />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={startNewChat}
            disabled={!hasTurns || pending}
            aria-label="New conversation"
            title="New conversation"
          >
            <NewChatWorkbenchIcon aria-hidden="true" />
          </Button>
          <Button variant="ghost" size="icon-sm" onClick={close} aria-label="Close agent" title="Close agent">
            <CloseWorkbenchIcon aria-hidden="true" />
          </Button>
        </div>
      </header>

      {sideList ? null : (
        <Collapse open={showThreads} lazy className="shrink-0">
          {history}
        </Collapse>
      )}

      <div className="flex min-h-0 flex-1">
        {sideList && threadsOpen ? history : null}
        <div className="flex min-w-0 flex-1 flex-col">
          {isEmpty ? (
            <div
              role="log"
              aria-label="Agent conversation"
              className={cn('flex min-h-0 flex-1 flex-col justify-end gap-3 overflow-y-auto pt-4', fullView ? cn(FULL_VIEW_COLUMN, 'pb-4') : 'px-3 pb-2')}
            >
              <div className="flex flex-col gap-1 px-3">
                <Text as="h3" variant="body" size="lg" weight="medium" leading="snug">
                  What should we analyse?
                </Text>
                <Text variant="body" tone="soft">
                  Describe a study in plain words. The agent collects inputs, proposes a plan and runs it after you approve.
                </Text>
              </div>
              {fullView ? null : <PromptSuggestions onPick={setDraft} />}
            </div>
          ) : (
            <AgentTranscript
              entries={entries}
              stream={stream}
              streamDone={streamDone}
              activeTools={activeTools}
              working={working || pending}
              pendingPrompt={pendingPrompt}
              reasoningSummaries={reasoningSummaries}
              contentClassName={fullView ? cn(FULL_VIEW_COLUMN, 'py-6') : undefined}
              after={after}
              aria-busy={pending || working}
            />
          )}

          <div className={cn('flex shrink-0 flex-col', fullView ? cn(FULL_VIEW_COLUMN, isEmpty ? 'pb-2' : 'pb-6') : 'px-3 pb-3')}>
            {(editHistory.length > 0 || editError !== null) && (
              <div className="pb-2">
                <AgentEditsCard
                  edits={editHistory}
                  pendingEditId={pendingEditId}
                  error={editError}
                  blocked={hasPendingApproval}
                  undoAvailable={canUndoEdits}
                  redoAvailable={canRedoEdits}
                  onUndo={undoEdit}
                  onRedo={redoEdit}
                  onClearError={clearEditError}
                />
              </div>
            )}
            <ModelSignInCard signIn={modelSignIn} onSignIn={() => void signInToModel()} />
            <AgentComposer />
          </div>
          {/* In full view an empty conversation stands in the middle of the page, with the prompts under the field. */}
          {isEmpty && fullView ? (
            <div className={cn('flex-1', FULL_VIEW_COLUMN)}>
              <PromptSuggestions onPick={setDraft} />
            </div>
          ) : null}
        </div>
      </div>

      <ConfirmDialog
        open={pendingDeleteConversation !== null}
        onOpenChange={(open) => {
          if (!open && mutatingThreadId === null) setPendingDeleteConversation(null)
        }}
        title="Delete conversation"
        description={
          pendingDeleteConversation
            ? `Permanently delete "${pendingDeleteConversation.title}" and its transcript? This cannot be undone.`
            : ''
        }
        confirmLabel="Delete"
        variant="destructive"
        confirmLoading={
          pendingDeleteConversation !== null && mutatingThreadId === pendingDeleteConversation.id
        }
        onConfirm={() => {
          if (pendingDeleteConversation) {
            void handleDeleteConversation(pendingDeleteConversation)
          }
        }}
      />
    </div>
  )
}
