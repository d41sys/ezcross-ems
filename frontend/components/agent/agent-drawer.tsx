'use client'

import { useEffect, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { ArrowLeft, ArrowUpRight, History, Maximize2, MessageSquare, PanelRight, Plus, Sparkles, SquarePen, X } from 'lucide-react'
import { Button, Collapse, Spinner, Text, SlidingHighlight } from '@/components/ui'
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

const PANEL_EASE = [0.22, 1, 0.36, 1] as const

/**
 * Docked, non-modal agent panel (OpenAI Codex app desktop / web style).
 * Animates smoothly on open, close, and transitions between Side panel and Full view.
 */
export function AgentDrawer() {
  const { isOpen, fullView } = useAgent()
  const reduceMotion = useReducedMotion()

  return (
    <AnimatePresence initial={false}>
      {isOpen ? <AgentPanel key="agent-panel" fullView={fullView} reduceMotion={Boolean(reduceMotion)} /> : null}
    </AnimatePresence>
  )
}

function AgentPanel({ fullView, reduceMotion }: { fullView: boolean; reduceMotion: boolean }) {
  const {
    isOpen,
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
    expanded,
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
    <motion.div
      role={isOpen ? 'dialog' : undefined}
      aria-label={isOpen ? 'AI Agent' : undefined}
      aria-hidden={!isOpen || undefined}
      inert={!isOpen}
      data-full-view={fullView ? 'true' : undefined}
      initial={
        reduceMotion
          ? false
          : fullView
            ? { opacity: 0, scale: 0.985, y: 10 }
            : { opacity: 0, x: 28 }
      }
      animate={{ opacity: 1, scale: 1, x: 0, y: 0 }}
      exit={
        reduceMotion
          ? { opacity: 0 }
          : fullView
            ? { opacity: 0, scale: 0.985, y: 8 }
            : { opacity: 0, x: 28 }
      }
      transition={{ duration: 0.24, ease: PANEL_EASE }}
      className={cn(
        // Below `lg` it lies over the page, parted by a hairline (no shadow anywhere); from `lg` up it is the right pane of
        // the shell, or expands smoothly into full-view chat focus when launched from Home.
        'fixed inset-y-0 right-0 z-50 flex w-full flex-col border-l border-(--border-default) bg-(--surface-bg) will-change-[transform,opacity]',
        'lg:static lg:z-auto lg:overflow-hidden lg:rounded-xl lg:border',
        'transition-[max-width,width,flex] duration-250 ease-(--ease-out-soft)',
        AGENT_MOTION,
        fullView
          ? 'max-w-none flex-1'
          : expanded
            ? 'max-w-[720px] lg:min-w-80 lg:shrink-0 lg:w-2/5'
            : 'max-w-[440px] lg:min-w-80 lg:shrink-0 lg:w-1/4',
      )}
    >
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-(--border-subtle) px-3">
        {fullView ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={close}
            aria-label="Back to Home"
            className="h-7 gap-1.5 rounded-md px-2 text-xs font-medium text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
          >
            <ArrowLeft className="size-3.5" aria-hidden="true" />
            <span>Home</span>
          </Button>
        ) : null}
        <Sparkles className="size-4 shrink-0 text-(--accent-text)" aria-hidden="true" />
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
              <PanelRight className="size-3.5" aria-hidden="true" />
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
              <Maximize2 aria-hidden="true" />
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
            <History aria-hidden="true" />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={startNewChat}
            disabled={!hasTurns || pending}
            aria-label="New conversation"
            title="New conversation"
          >
            <SquarePen aria-hidden="true" />
          </Button>
          <Button variant="ghost" size="icon-sm" onClick={close} aria-label="Close agent" title="Close agent">
            <X aria-hidden="true" />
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
              <Plus aria-hidden="true" />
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
                          <MessageSquare className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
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
                    <ArrowUpRight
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
    </motion.div>
  )
}
