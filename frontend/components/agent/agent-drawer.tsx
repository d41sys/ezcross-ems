'use client'

import { useEffect, useState } from 'react'
import {
  AgentWorkbenchIcon,
  ArrowLeftWorkbenchIcon,
  ArrowUpRightWorkbenchIcon,
  Button,
  CloseWorkbenchIcon,
  Collapse,
  HistoryWorkbenchIcon,
  MaximizeWorkbenchIcon,
  NewChatWorkbenchIcon,
  PlusWorkbenchIcon,
  SidePanelWorkbenchIcon,
  SlidingHighlight,
  Spinner,
  Text,
  ThreadMessageIcon,
} from '@/components/ui'
import { useAgentStore } from '@/lib/agent/use-agent-store'
import { listConversations } from '@/lib/api/agent'
import { getEnvironments } from '@/lib/api/environments'
import { getAlgorithms, getEngines, getKpis, type ServiceType } from '@/lib/api/experiments'
import { formatRelativeTime } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { AgentConversation, ConversationState, InputCard } from '@/types/agent'
import { AGENT_PROMPT_SUGGESTIONS, AgentComposer } from './agent-composer'
import { useAgent } from './agent-provider'
import { AGENT_MOTION, AgentStatusGlyph, type AgentStatusTone } from './agent-primitives'
import { AgentTranscript, FileDiffCard } from './agent-transcript'
import { AgentsPanel } from './agents-panel'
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
  const fieldOptions = useInputFieldOptions(cards, token)
  const [showThreads, setShowThreads] = useState(false)
  const [conversations, setConversations] = useState<AgentConversation[]>([])
  const [loadingThreads, setLoadingThreads] = useState(false)

  const hasTurns =
    entries.some(e => e.type === 'message' && e.message.role !== 'toolResult') || stream !== null

  useEffect(() => {
    if (!showThreads || !token) return
    let cancelled = false
    ;(async () => {
      await Promise.resolve()
      if (cancelled) return
      setLoadingThreads(true)
      try {
        const list = await listConversations(token)
        if (!cancelled) setConversations(list)
      } catch (err) {
        if (!cancelled) console.error('Failed to list conversations', err)
      } finally {
        if (!cancelled) setLoadingThreads(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [showThreads, token])

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [close])

  const state = conversation ? STATE_META[conversation.state] : null
  // A loaded conversation can hold inputs, a plan or a run before any message (seeded, or created by API).
  const hasState = cards.length > 0 || plan !== null || run !== null || (questions?.length ?? 0) > 0 || specialists.length > 0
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
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-(--border-subtle) px-3">
        {fullView ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={close}
            aria-label="Back to Home"
            className="h-7 gap-1.5 rounded-md px-2 text-xs font-medium text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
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

        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          {fullView ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={exitFullView}
              aria-label="Dock as side panel"
              title="Dock as right side panel"
              className="h-7 gap-1.5 rounded-md px-2 text-xs font-medium text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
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
          className="flex max-h-[300px] flex-col gap-2 border-b border-(--border-subtle) px-4 py-3"
        >
          <div className="flex items-center justify-between">
            <Text as="h3" variant="eyebrow">
              Past conversations
            </Text>
            <Button type="button" variant="ghost" size="sm" onClick={startNewChat} className="h-7 gap-1 px-2.5 [&_svg]:size-3.5">
              <PlusWorkbenchIcon aria-hidden="true" />
              New chat
            </Button>
          </div>

          <div className="relative isolate -mx-2 min-h-0 flex-1 overflow-y-auto">
            <SlidingHighlight items="[data-slot=button]" className="rounded-md bg-(--surface-hover)" />
            {loadingThreads ? (
              <div className="flex justify-center py-4">
                <Spinner size="sm" ariaLabel="Loading conversations" />
              </div>
            ) : conversations.length === 0 ? (
              <Text as="p" variant="caption" align="center" className="py-3">
                No past conversations found.
              </Text>
            ) : (
              <ul className="flex flex-col">
                {conversations.map(conv => {
                  const isActive = conversation?.id === conv.id
                  return (
                    <li key={conv.id}>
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
                          'flex h-8 w-full justify-between gap-3 rounded-md px-2 font-normal text-(--text-soft) hover:text-(--text-default)',
                          isActive && 'bg-(--surface-hover) text-(--text-default)',
                        )}
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          <ThreadMessageIcon className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
                          <Text as="span" className="text-xs" truncate>
                            {conv.title}
                          </Text>
                        </span>
                        <Text as="span" size="2xs" mono tone="muted" className="shrink-0">
                          {formatRelativeTime(conv.created_at)}
                        </Text>
                      </Button>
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
            'flex flex-1 flex-col justify-end gap-4 overflow-y-auto px-4 pb-2',
            fullView && 'mx-auto w-full max-w-3xl justify-center',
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
            <SlidingHighlight items="[data-slot=button]" className="rounded-md bg-(--surface-hover)" />
            <ul className="flex flex-col" aria-label="Suggested prompts">
              {AGENT_PROMPT_SUGGESTIONS.map(suggestion => (
                <li key={suggestion}>
                  <Button
                    type="button"
                    variant="bare"
                    size="bare"
                    onClick={() => setDraft(suggestion)}
                    className="group flex h-9 w-full justify-between gap-3 rounded-md px-2 font-normal text-(--text-soft) hover:text-(--text-default)"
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
        <AgentComposer />
      </div>
    </div>
  )
}
