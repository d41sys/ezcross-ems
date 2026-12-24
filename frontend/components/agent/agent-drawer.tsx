'use client'

import { useEffect, useState } from 'react'
import {
  AgentWorkbenchIcon,
  ArchiveWorkbenchIcon,
  ArrowLeftWorkbenchIcon,
  ArrowUpRightWorkbenchIcon,
  Button,
  CloseWorkbenchIcon,
  Collapse,
  ConfirmDialog,
  HistoryWorkbenchIcon,
  MaximizeWorkbenchIcon,
  NewChatWorkbenchIcon,
  PlusWorkbenchIcon,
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
const STATE_META: Record<ConversationState, { label: string; tone: AgentStatusTone }> = {
  collecting: { label: 'Collecting inputs', tone: 'pending' },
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
  const [showThreads, setShowThreads] = useState(false)
  const [threadFilter, setThreadFilter] = useState<'active' | 'archived'>('active')
  const [conversations, setConversations] = useState<AgentConversation[]>([])
  const [loadingThreads, setLoadingThreads] = useState(false)
  const [mutatingThreadId, setMutatingThreadId] = useState<number | null>(null)
  const [threadError, setThreadError] = useState<string | null>(null)
  const [pendingDeleteConversation, setPendingDeleteConversation] = useState<AgentConversation | null>(null)

  const hasTurns =
    entries.some(e => e.type === 'message' && e.message.role !== 'toolResult') || stream !== null

  useEffect(() => {
    if (!showThreads || !token) return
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
  }, [showThreads, token])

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

  const state = conversation ? STATE_META[conversation.state] : null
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

  return (
    <div className="flex h-full min-h-0 min-w-[300px] flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-(--border-subtle) px-4">
        {fullView ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={close}
            aria-label="Back to Home"
            className="-ml-2 h-7 gap-1.5 rounded-[6px] px-2 text-xs font-medium text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
          >
            <ArrowLeftWorkbenchIcon className="size-3.5" aria-hidden="true" />
            <span>Home</span>
          </Button>
        ) : null}
        <AgentWorkbenchIcon className="size-4 shrink-0 text-(--accent-text)" aria-hidden="true" />
        <Text as="h2" variant="body" weight="medium" className="shrink-0">
          Agent
        </Text>

        {conversation && (
          <Text as="span" variant="body" tone="muted" truncate title={conversation.title} className="min-w-0">
            {conversation.title}
          </Text>
        )}

        {state && (
          <div className="flex min-w-0 items-center gap-1.5">
            <AgentStatusGlyph tone={state.tone} />
            <Text as="span" truncate className="text-eyebrow-sm text-(--text-muted)">
              {state.label}
            </Text>
          </div>
        )}

        <div className="-mr-1.5 ml-auto flex shrink-0 items-center gap-0.5">
          {fullView ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={exitFullView}
              aria-label="Dock as side panel"
              title="Dock as right side panel"
              className="h-7 gap-1.5 rounded-(--radius-sm) px-2 text-xs font-medium text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
            >
              <SidePanelWorkbenchIcon className="size-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Side panel</span>
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={toggleFullView}
              aria-label="Open full view"
              title="Open full view"
            >
              <MaximizeWorkbenchIcon aria-hidden="true" />
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setShowThreads(prev => !prev)}
            aria-label="Conversation history"
            aria-expanded={showThreads}
            title="Conversation history"
            className={cn(showThreads && 'bg-(--surface-hover) text-(--text-default)')}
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

      <Collapse open={showThreads} lazy className="shrink-0">
        <section
          aria-label="Conversation history"
          className="flex max-h-[320px] flex-col gap-2.5 border-b border-(--border-subtle) px-4 py-3"
        >
          <div className="flex items-center justify-between gap-2">
            <Text as="h3" variant="eyebrow">
              Past conversations
            </Text>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={startNewChat}
              className="-mr-2 h-7 gap-1 rounded-[6px] px-2 text-xs text-(--text-soft) hover:text-(--text-default) [&_svg]:size-3.5"
            >
              <PlusWorkbenchIcon aria-hidden="true" />
              New chat
            </Button>
          </div>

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
            {loadingThreads ? (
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
                          setShowThreads(false)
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
      </Collapse>

      {isEmpty ? (
        <div
          className={cn(
            'flex flex-1 flex-col justify-center gap-4 overflow-y-auto px-4 py-6',
            fullView && 'mx-auto w-full max-w-3xl',
          )}
          role="log"
          aria-label="Agent conversation"
        >
          <div className="flex flex-col gap-1.5">
            <Text as="div" variant="eyebrow">
              DigiRES agent
            </Text>
            <Text as="h3" variant="body" size="base" weight="medium" leading="snug">
              What should we analyse?
            </Text>
            <Text variant="body" tone="soft">
              Describe a study in plain words. The agent collects inputs, proposes a plan and runs it after you approve.
            </Text>
          </div>

          <div className="relative isolate -mx-2">
            <SlidingHighlight items="[data-slot=button]" className="rounded-(--radius-sm) bg-(--surface-hover)" />
            <ul className="flex flex-col" aria-label="Suggested prompts">
              {AGENT_PROMPT_SUGGESTIONS.map(suggestion => (
                <li key={suggestion}>
                  <Button
                    type="button"
                    variant="bare"
                    size="bare"
                    onClick={() => setDraft(suggestion)}
                    className="group flex h-9 w-full justify-between gap-3 rounded-(--radius-sm) px-2 font-normal text-(--text-soft) hover:text-(--text-default)"
                  >
                    <Text as="span" truncate>
                      {suggestion}
                    </Text>
                    <ArrowUpRightWorkbenchIcon
                      aria-hidden="true"
                      className="size-3.5 shrink-0 text-(--text-muted) transition-transform duration-150 group-hover:-translate-y-px group-hover:translate-x-px motion-reduce:transition-none"
                    />
                  </Button>
                </li>
              ))}
            </ul>
          </div>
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
          contentClassName={fullView ? 'mx-auto w-full max-w-3xl px-6 py-6' : undefined}
          after={after}
          aria-busy={pending || working}
        />
      )}

      <div className={cn(fullView && 'mx-auto w-full max-w-3xl')}>
        {(editHistory.length > 0 || editError !== null) && (
          <div className="px-4 pt-2">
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
