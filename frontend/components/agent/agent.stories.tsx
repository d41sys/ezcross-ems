import { useEffect, useState, type ComponentProps, type ReactNode } from 'react'
import type { Decorator, Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { SlidersHorizontal } from '@/components/ui/solar-icons'
import { Button, CodeBlock, Text } from '@/components/ui'
import { codexModel } from './__fixtures__/model'
import type { AgentFrame, AgentContextUsage, AgentModel, ToolResultMessage } from '@/lib/agent/frames'
import { agentMessageToWire } from '@/lib/agent/rest-source'
import { AgentStore } from '@/lib/agent/store'
import { useAgentStore } from '@/lib/agent/use-agent-store'
import { fixtureSource, pausedStreamScript, realisticStreamScript, streamedTurnScript } from './__fixtures__/source'
import type { AgentEvent, AgentMessage, AgentPlan, AgentRun, InputCard } from '@/types/agent'
import { AgentProvider } from './agent-provider'
import { AgentDrawer } from './agent-drawer'
import { AgentComposer } from './agent-composer'
import { AgentBlock, AgentStatusGlyph, type AgentStatusTone } from './agent-primitives'
import { AgentThinking, AgentTurn } from './agent-transcript'
import { FileDiffCard } from './file-diff-card'
import { ModelSignInCard } from './model-sign-in-card'
import { PlanReviewCard } from './plan-review-card'
import { QuestionsCard } from './questions-card'
import { RunProgressCard } from './run-progress-card'
import { AgentsPanel } from './agents-panel'
import type { SpecialistSnapshot } from '@/lib/agent/frames'
import { StructuredInputCards } from './structured-input-cards'
import { ToolCallList, ToolView, type ToolViewProps } from './tool-render/tool-view'
import { AgentMarkdown } from './agent-markdown'
import { ToolResultsContext } from './answer-ui/tool-results'
import {
  allCompletedEvents,
  approval,
  approvedPlan,
  cards,
  conversation,
  errorMessage,
  fieldOptions,
  messages,
  messageWithReasoning,
  optionApi,
  pastConversations,
  planRevisionDiff,
  proposedPlan,
  run,
  sendMessageResponse,
  specialistEvents,
  toolExecEvents,
} from './__fixtures__/agent'

/* ── Fixtures local to the stories ─────────────────────────────────── */

const runArgs = { service: 'optimisation', environment_id: 12, algorithm_ids: ['milp_highs'], kpi_ids: ['peak_kw'] }
const toolSuccess: ToolViewProps = {
  name: 'run_experiment',
  args: runArgs,
  result: { content: [], isError: false, details: { outcome: 'ok', data: { run: run('queued') }, duration_s: 0.214 } },
}
const toolFailure: ToolViewProps = {
  name: 'get_explanation_artifact',
  args: { artifact_id: 15 },
  result: {
    content: [{ type: 'text', text: 'Tool execution failed' }],
    isError: true,
    details: { error: 'Tool execution failed', error_code: 'PermissionError', duration_s: 0.031 },
  },
}

const sampleDiff = `@@ -1,6 +1,9 @@
 {
-  "service": "optimisation",
+  "service": "forecasting",
+  "algorithm_ids": ["milp_highs", "rule_based_soc"],
+  "kpi_ids": ["peak_kw", "energy_cost_eur"],
+  "forecast_horizon_days": 60,
   "connection_limit_kw": 630
 }`

const confirmedCards = cards.map(c => ({ ...c, status: 'confirmed' as const, error: null, value: c.value ?? 'day_ahead' }))

const questions = ['Which month should the study cover?', 'Should the heat pumps be flexible?']
const TONES: AgentStatusTone[] = ['done', 'active', 'pending', 'warning', 'failed', 'idle']

/* ── Harness ────────────────────────────────────────────────────────── */

interface SeedProps {
  model?: AgentModel
  context?: AgentContextUsage
  signIn?: boolean
  seeded?: AgentMessage[]
  plan?: AgentPlan
  /** Input cards seeded with the plan; defaults to the mixed-status fixture. */
  planCards?: InputCard[]
  run?: AgentRun
  questions?: string[]
  pending?: boolean
  events?: AgentEvent[]
  draft?: string
  expanded?: boolean
}

/** Builds omp frames that reproduce a drawer seed (conversation, turns, EMS, tools). */
function seedFrames(seed: SeedProps): AgentFrame[] {
  const frames: AgentFrame[] = []
  const planCards = seed.planCards ?? cards

  if (seed.seeded) {
    const entries = seed.seeded.map(message => {
      const wire = agentMessageToWire(message)
      return { type: 'message' as const, id: wire.id ?? `msg_${message.id}`, message: wire }
    })
    frames.push({
      t: 'snapshot',
      conversation,
      entries,
      working: false,
      activeTools: [],
    })
    for (const message of seed.seeded) {
      if (!message.reasoning_summary && message.reasoning_duration_s == null) continue
      frames.push({
        t: 'ems',
        kind: 'reasoning_summary',
        messageId: `msg_${message.id}`,
        summary: message.reasoning_summary ?? '',
        duration_s: message.reasoning_duration_s ?? 0,
      })
    }
  }

  if (seed.plan) {
    frames.push({ t: 'ems', kind: 'cards', cards: planCards })
    frames.push({ t: 'ems', kind: 'plan', plan: seed.plan })
  }
  if (seed.run) frames.push({ t: 'ems', kind: 'run', run: seed.run })
  if (seed.model) frames.push({ t: 'ems', kind: 'model', model: seed.model })
  if (seed.context) frames.push({ t: 'ems', kind: 'context', usage: seed.context })
  if (seed.signIn) frames.push({ t: 'ems', kind: 'model-sign-in', signIn: { account: 'ChatGPT', status: 'required' } })
  if (seed.questions) frames.push({ t: 'ems', kind: 'questions', questions: seed.questions })
  if (seed.pending) frames.push({ t: 'event', event: { type: 'agent_start' } })

  if (seed.events) {
    for (const event of seed.events) {
      if (event.event_type !== 'tool_exec') continue
      const p = event.payload
      const tool = typeof p.tool === 'string' ? p.tool : 'unknown'
      const callId = typeof p.call_id === 'string' ? p.call_id : `call_${event.sequence}`
      const success = p.success !== false
      const error = typeof p.error === 'string' ? p.error : undefined
      frames.push({
        t: 'event',
        event: {
          type: 'message_end',
          message: {
            role: 'toolResult',
            id: `msg_tool_${callId}`,
            toolCallId: callId,
            toolName: tool,
            content: [{ type: 'text', text: error ?? '' }],
            details: {
              outcome: success ? 'ok' : 'failed',
              data: p.result,
              arguments: p.arguments,
              duration_s: p.duration_s,
              error,
              error_code: p.error_code,
            },
            isError: !success,
            timestamp: Date.parse(conversation.created_at),
          },
        },
      })
    }
  }

  return frames
}

function createSeededStore(seed: SeedProps): AgentStore {
  const store = new AgentStore()
  for (const frame of seedFrames(seed)) store.applyFrameForTest(frame)
  return store
}

type DrawerSeed = SeedProps

function Drawer(seed: DrawerSeed = {}) {
  const [store] = useState(() => createSeededStore(seed))
  return (
    <AgentProvider
      store={store}
      initialOpen
      initialDraft={seed.draft ?? ''}
      initialExpanded={seed.expanded ?? false}
      initialConversationId={seed.seeded ? conversation.id : null}
    >
      <AgentDrawer />
    </AgentProvider>
  )
}

const drawer = (seed: DrawerSeed = {}) =>
  function DrawerStory() {
    return <Drawer {...seed} />
  }

/** The docked drawer is `position: fixed`; the transform makes this frame its containing block. */
function DrawerFrame({ label, ...seed }: DrawerSeed & { label: string }) {
  return (
    <div className="flex flex-col gap-2">
      <Text variant="caption">{label}</Text>
      <div className="relative h-[600px] overflow-hidden rounded-lg border border-(--border-default) bg-(--surface-canvas) [transform:translateZ(0)]">
        <Drawer {...seed} />
      </div>
    </div>
  )
}

/** Composer with the provider's messages above it, so sends are visible. */
function Composer(seed: SeedProps = {}) {
  const [store] = useState(() => createSeededStore(seed))
  return (
    <AgentProvider
      store={store}
      initialDraft={seed.draft ?? ''}
      initialConversationId={seed.seeded ? conversation.id : null}
    >
      <ComposerFrame />
    </AgentProvider>
  )
}

function ComposerFrame() {
  const entries = useAgentStore(s => s.entries)
  const reasoning = useAgentStore(s => s.reasoningSummaries)
  return (
    <div className="flex flex-col rounded-lg border border-(--border-default) bg-(--surface-bg)">
      {entries.length > 0 && (
        <div className="flex flex-col gap-4 p-4">
          {entries.map(entry => {
            if (entry.type !== 'message' || entry.message.role === 'toolResult') return null
            const summary = entry.message.id ? reasoning.get(entry.message.id) : undefined
            const turn =
              entry.message.role === 'user'
                ? {
                    id: entry.id,
                    role: 'user' as const,
                    content: typeof entry.message.content === 'string' ? entry.message.content : '',
                  }
                : {
                    id: entry.id,
                    role: 'assistant' as const,
                    content:
                      entry.message.content
                        .filter((b): b is { type: 'text'; text: string } => b.type === 'text')
                        .map(b => b.text)
                        .join('') || entry.message.errorMessage || '',
                    isError: entry.message.stopReason === 'error',
                    reasoning_summary: summary?.summary,
                    reasoning_duration_s: summary?.durationS,
                  }
            return <AgentTurn key={entry.id} turn={turn} />
          })}
        </div>
      )}
      <AgentComposer />
    </div>
  )
}

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text as="h2" variant="eyebrow" tone="muted">
          {title}
        </Text>
        <Text size="sm" tone="soft" leading="relaxed">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function State({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Text variant="caption">{label}</Text>
      {children}
    </div>
  )
}

const GRID = 'grid items-start gap-6 md:grid-cols-2 2xl:grid-cols-3'

const narrow: Decorator = Story => (
  <div className="max-w-md p-4">
    <Story />
  </div>
)

/* ── Meta ───────────────────────────────────────────────────────────── */

const meta: Meta = {
  title: 'Features/Agent',
  parameters: {
    layout: 'fullscreen',
    // First matching key wins: specific paths before their prefixes.
    mockApi: {
      '/approve': approval,
      '/messages': sendMessageResponse,
      '/api/v1/agent/conversations': pastConversations,
      '/algorithms': optionApi.algorithms,
      '/engines': optionApi.engines,
      '/environments': optionApi.environments,
    },
  },
}

export default meta
type Story = StoryObj

const composerApi = {
  '/messages': sendMessageResponse,
  '/api/v1/agent/conversations': conversation,
}

/* ── Overview ───────────────────────────────────────────────────────── */

/** Every agent building block in its key states; the docked drawer appears framed at the end. */
export const Overview: Story = {
  render: () => (
    <div className="flex flex-col gap-10 p-8">
      <Section title="Composer" description="One field with a quiet frame (no hover or focus ring): model and effort on the left, context and Send on the right. Enter sends; the send button locks while the agent answers.">
        <div className={GRID}>
          <State label="Empty">
            <Composer />
          </State>
          <State label="Typing">
            <Composer draft="Size a battery for peak shaving at a 630 kW connection" />
          </State>
          <State label="Streaming (send locked)">
            <Composer seeded={messages.slice(0, 1)} draft="Also add a heat pump scenario" pending />
          </State>
        </div>
      </Section>

      <Section title="Transcript" description="Right-aligned user bubbles, unboxed assistant prose, error turns and the working line (shimmering label with the seconds so far) until the answer starts.">
        <div className={GRID}>
          <State label="Turns + working line">
            <div className="flex flex-col gap-4">
              {messages.map(m => (
                <AgentTurn key={m.id} message={m} />
              ))}
              <AgentThinking />
            </div>
          </State>
          <State label="Error turn">
            <div className="flex flex-col gap-4">
              <AgentTurn message={messages[2]} />
              <AgentTurn message={errorMessage} />
            </div>
          </State>
          <State label="Working line (custom label)">
            <AgentThinking label="Planning" />
          </State>
        </div>
      </Section>

      <Section title="Thought row" description="'Thought for 12s' is a plain row; opening it reveals the sanitised reasoning summary.">
        <div className={GRID}>
          <State label="Reasoning turn (collapsed)">
            <AgentTurn message={messageWithReasoning} />
          </State>
        </div>
      </Section>

      <Section title="Status glyphs and block" description="The shared status glyph for every tone, and the framed block used by plan, inputs and specialist activity.">
        <div className={GRID}>
          <State label="Status glyphs">
            <ul className="flex flex-col gap-2">
              {TONES.map(tone => (
                <li key={tone} className="flex items-center gap-2.5">
                  <AgentStatusGlyph tone={tone} />
                  <Text as="span" variant="eyebrow" tone="muted">
                    {tone}
                  </Text>
                </li>
              ))}
            </ul>
          </State>
          <State label="Block">
            <AgentBlock
              title="Grid connection"
              icon={<SlidersHorizontal />}
              meta={
                <Text as="span" variant="caption" mono>
                  630 kW
                </Text>
              }
              footer={<Text variant="caption">Source: Liander contract NL-2026-0412</Text>}
            >
              <Text variant="body" tone="soft" className="px-3 py-3">
                Import limit 630 kW, export limit 400 kW. Peak on Jul 24 reached{' '}
                <Text as="span" mono tone="default">
                  598 kW
                </Text>
                .
              </Text>
            </AgentBlock>
          </State>
        </div>
      </Section>

      <Section title="Tool calls" description="One lean row per call: status glyph, mono tool name, argument digest, duration. Opening it shows one compact Args / Result code block (scrolls past 12 rem) or the error. A hover box glides between rows.">
        <div className={GRID}>
          <State label="Collapsed rows">
            <ToolCallList>
              <ToolView {...toolSuccess} />
              <ToolView {...toolFailure} />
              <ToolView
                name="list_environments"
                args={{}}
                result={{ content: [], isError: false, details: { outcome: 'ok', data: { count: 2 }, duration_s: 0.012 } }}
              />
            </ToolCallList>
          </State>
          <State label="Success (expanded)">
            <ToolCallList>
              <ToolView {...toolSuccess} defaultOpen />
            </ToolCallList>
          </State>
          <State label="Failed (expanded)">
            <ToolCallList>
              <ToolView {...toolFailure} defaultOpen />
            </ToolCallList>
          </State>
        </div>
      </Section>

      <Section title="Plan review" description="One status in the header, plain values per row, warnings as a quiet list and a single Approve action.">
        <div className={GRID}>
          <State label="Awaiting approval">
            <PlanReviewCard plan={proposedPlan} cards={cards} onApprove={fn()} />
          </State>
          <State label="Approved">
            <PlanReviewCard plan={approvedPlan} cards={cards} onApprove={fn()} />
          </State>
          <State label="Draft (collecting inputs)">
            <PlanReviewCard plan={{ ...proposedPlan, state: 'collecting' }} cards={cards} onApprove={fn()} />
          </State>
          <State label="Stale (superseded)">
            <PlanReviewCard plan={{ ...proposedPlan, state: 'superseded' }} cards={cards} onApprove={fn()} />
          </State>
          <State label="Read-only (no approve action)">
            <PlanReviewCard plan={proposedPlan} cards={cards} />
          </State>
          <State label="No warnings">
            <PlanReviewCard plan={{ ...proposedPlan, payload: { ...proposedPlan.payload, warnings: [] } }} cards={cards} onApprove={fn()} />
          </State>
        </div>
      </Section>

      <Section title="Run progress" description="Status line for a run: glyph, run id, status, start time and cancel while it can still be stopped.">
        <div className={GRID}>
          {(['queued', 'running', 'completed', 'failed', 'cancelled'] as const).map(status => (
            <State key={status} label={status}>
              <RunProgressCard run={run(status)} onCancel={fn()} />
            </State>
          ))}
          <State label="running · without cancel">
            <RunProgressCard run={run('running')} />
          </State>
        </div>
      </Section>

      <Section title="Specialist activity" description="Collapsible log of specialist agents with a progress hairline. The header toggle and Cancel share one flat hover; without Cancel the toggle spans the row. A hover box glides between specialist rows. Renders nothing before the first specialist event.">
        <div className={GRID}>
          <State label="Collapsed">
            <AgentsPanel events={specialistEvents} onCancel={fn()} />
          </State>
          <State label="Expanded · in progress">
            <AgentsPanel events={specialistEvents} onCancel={fn()} defaultExpanded />
          </State>
          <State label="Expanded · all completed (no cancel, full-width toggle)">
            <AgentsPanel events={allCompletedEvents} onCancel={fn()} defaultExpanded />
          </State>
          <State label="No events (renders nothing)">
            <AgentsPanel events={[]} onCancel={fn()} />
          </State>
        </div>
      </Section>

      <Section title="Structured input cards" description="Extracted inputs: option fields (service, price signal, registries) edit through a Select, numbers through a unit input, the rest as text. Renders nothing before extraction.">
        <div className={GRID}>
          <State label="Mixed statuses">
            <StructuredInputCards cards={cards} fieldOptions={fieldOptions} onCardUpdate={fn()} />
          </State>
          <State label="All confirmed">
            <StructuredInputCards cards={confirmedCards} fieldOptions={fieldOptions} onCardUpdate={fn()} />
          </State>
          <State label="Empty (renders nothing)">
            <StructuredInputCards cards={[]} fieldOptions={fieldOptions} onCardUpdate={fn()} />
          </State>
        </div>
      </Section>

      <Section title="File diff" description="Server-computed plan revision diff with added and removed line counts.">
        <div className={GRID}>
          <State label="Collapsed">
            <FileDiffCard filePath="Plan v3" additions={4} deletions={1} diff={sampleDiff} defaultExpanded={false} />
          </State>
          <State label="Expanded">
            <FileDiffCard filePath="Plan v3" additions={4} deletions={1} diff={sampleDiff} defaultExpanded />
          </State>
        </div>
      </Section>

      <Section title="Drawer states" description="The docked drawer, framed: open questions, thinking, a revised plan with tool calls, and an error turn. Full-size drawer states are separate stories.">
        <div className="grid gap-6 md:grid-cols-2 2xl:grid-cols-4">
          <DrawerFrame label="Open questions" seeded={messages.slice(0, 2)} questions={questions} />
          <DrawerFrame label="Thinking" seeded={messages.slice(0, 1)} pending />
          <DrawerFrame
            label="Plan revision + tool calls"
            seeded={messages}
            plan={{ ...proposedPlan, version: 3, diff: planRevisionDiff, diff_additions: 2, diff_deletions: 1 }}
            events={toolExecEvents}
          />
          <DrawerFrame label="Error turn" seeded={[...messages.slice(0, 2), errorMessage]} />
        </div>
      </Section>
    </div>
  ),
}

/* ── Drawer (full-screen shell) ─────────────────────────────────────── */

/** Empty drawer: intro and suggested prompts above the composer. */
export const DrawerEmpty: Story = { render: drawer() }

/** First use: the model's account still needs a sign-in. */
export const DrawerSignIn: Story = { render: drawer({ signIn: true }) }

/** Expanded drawer (~720px) with the expand toggle pressed. */
export const DrawerExpanded: Story = { render: drawer({ seeded: messages, expanded: true }) }

const connect = fn(() => () => {})

/** Full view keeps the past conversations beside the chat; docked, the list closes on a pick. */
export const DrawerFullViewConversations: Story = {
  render: function FullViewConversations() {
    const [store] = useState(() => createSeededStore({ seeded: messages }))
    const [source] = useState(() => ({ ...fixtureSource([]), connect }))
    return (
      <AgentProvider store={store} source={source} initialOpen initialConversationId={conversation.id}>
        <AgentDrawer />
      </AgentProvider>
    )
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const history = () => canvas.getByRole('button', { name: 'Conversation history' })
    const list = () => canvas.queryByRole('region', { name: 'Conversation history' })
    const pick = async (index: number) => {
      const { id, title } = pastConversations[index]
      connect.mockClear()
      await userEvent.click(await canvas.findByRole('button', { name: new RegExp(`^${title}`) }))
      await waitFor(() => expect(connect).toHaveBeenCalledWith(id, expect.anything()))
    }

    await userEvent.click(await canvas.findByRole('button', { name: 'Open full view' }))
    await waitFor(() => expect(list()).toBeVisible())
    await pick(0)
    await expect(list()).toBeVisible()
    await userEvent.click(history())
    await expect(list()).toBeNull()
    await userEvent.click(history())
    await expect(list()).toBeVisible()

    await userEvent.click(canvas.getByRole('button', { name: 'Dock as side panel' }))
    await expect(history()).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(history())
    await pick(1)
    await expect(history()).toHaveAttribute('aria-expanded', 'false')
  },
}

export const DrawerConversation: Story = { render: drawer({ seeded: messages }) }

/** Plan proposed and awaiting approval. */
export const DrawerPlanPending: Story = { render: drawer({ seeded: messages, plan: proposedPlan }) }

/** Plan approved and its run in progress. */
export const DrawerRunning: Story = { render: drawer({ seeded: messages, plan: approvedPlan, run: run('running') }) }

/** Approve starts the run: the plan flips to approved and the run status line appears. */
export const DrawerApprovePlan: Story = {
  render: drawer({ seeded: messages, plan: proposedPlan, planCards: confirmedCards }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: 'Approve' }))
    await expect(await canvas.findByRole('status', { name: /run 1042 queued/i })).toBeInTheDocument()
    await expect(canvas.getByText('Plan approved')).toBeInTheDocument()
  },
}

/** History polls during the run: queued → running → completed, then the run's reply lands once. Polling then stops. */
function runPollingApi() {
  const runReply: AgentMessage = {
    ...messages[1],
    id: 50,
    content: 'The run finished: MILP cuts the July grid peak by 18% against rule-based dispatch.',
    reasoning_summary: null,
    reasoning_duration_s: null,
  }
  const sequence = [
    { run: run('running'), messages },
    { run: { ...run('completed'), finished_at: '2026-09-22T08:30:00Z' }, messages: [...messages, runReply] },
  ]
  let polls = 0
  return {
    '/approve': approval,
    '/messages': () => {
      const step = sequence[Math.min(polls++, sequence.length - 1)]
      return { messages: step.messages, cards: confirmedCards, plan: approvedPlan, run: step.run }
    },
    '/api/v1/agent/conversations/': (url: string) =>
      url.endsWith(`/${conversation.id}`)
        ? { ...conversation, state: polls >= sequence.length ? 'completed' : 'running' }
        : pastConversations,
  }
}

export const DrawerRunPolling: Story = {
  parameters: { mockApi: runPollingApi() },
  render: drawer({ seeded: messages, plan: proposedPlan, planCards: confirmedCards }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: 'Approve' }))
    await expect(await canvas.findByRole('status', { name: /run 1042 queued/i })).toBeInTheDocument()
    await expect(await canvas.findByRole('status', { name: /run 1042 running/i }, { timeout: 5000 })).toBeInTheDocument()
    await expect(await canvas.findByRole('status', { name: /run 1042 completed/i }, { timeout: 5000 })).toBeInTheDocument()
    await expect(canvas.getAllByText(/MILP cuts the July grid peak/)).toHaveLength(1)
  },
}

/** Choosing an open question starts the answer in the composer. */
function DrawerAnswerQuestionDemo({ source }: { source: ReturnType<typeof fixtureSource> }) {
  const [store] = useState(() => createSeededStore({ seeded: messages.slice(0, 2), questions }))
  return (
    <AgentProvider store={store} source={source} initialOpen initialConversationId={conversation.id}>
      <AgentDrawer />
    </AgentProvider>
  )
}

const answerSource = fixtureSource([])

/** Open questions are answered inline; Send answers posts one message with every answered pair. */
export const DrawerAnswerQuestion: Story = {
  render: () => <DrawerAnswerQuestionDemo source={answerSource} />,
  play: async ({ canvasElement }) => {
    answerSource.calls.length = 0
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByRole('textbox', { name: questions[0] }), 'July{Enter}')
    await userEvent.type(await canvas.findByRole('textbox', { name: questions[1] }), 'Yes, within 2 °C{Enter}')
    await expect(canvas.getByRole('tab', { name: 'Review' })).toHaveAttribute('aria-selected', 'true')
    await expect(canvas.getByRole('button', { name: /edit answer to: which month/i })).toHaveTextContent('July')
    await expect(canvas.getByRole('button', { name: /edit answer to: should the heat pumps/i })).toHaveTextContent('Yes, within 2 °C')
    await expect(canvas.getByLabelText('Agent message input')).toHaveValue('')
    await userEvent.click(canvas.getByRole('button', { name: 'Send answers' }))
    await waitFor(() => expect(answerSource.calls).toHaveLength(1))
    await expect(answerSource.calls[0]).toEqual({
      method: 'answer',
      args: [
        [
          { question: questions[0], answer: 'July' },
          { question: questions[1], answer: 'Yes, within 2 °C' },
        ],
      ],
    })
    await expect(await canvas.findByText('2/2 answered')).toBeInTheDocument()
    await expect(canvas.queryByRole('tablist')).toBeNull()
  },
}

const studyQuestions = [...questions, 'Which tariff applies to the site?']
const never = () => new Promise<never>(() => {})
const fail = async () => {
  throw new Error('offline')
}

/** Every questions-card state: Q1 active, mid-way, review, sending, error, answered. */
export const QuestionsCardStates: Story = {
  decorators: [narrow],
  render: () => (
    <div className="flex flex-col gap-4">
      <QuestionsCard questions={studyQuestions} onSubmit={async () => {}} />
      <QuestionsCard questions={studyQuestions} onSubmit={async () => {}} initialAnswers={['July']} initialTab={1} />
      <QuestionsCard questions={studyQuestions} onSubmit={async () => {}} initialAnswers={['July', '', 'Dynamic day-ahead']} initialTab="review" />
      <QuestionsCard questions={studyQuestions} onSubmit={never} initialAnswers={['July', 'Yes']} initialTab="review" initialStatus="sending" />
      <QuestionsCard questions={studyQuestions} onSubmit={fail} initialAnswers={['July', 'Yes']} initialTab="review" initialStatus="error" />
      <QuestionsCard questions={studyQuestions} onSubmit={async () => {}} initialAnswers={['July', '', 'Dynamic day-ahead']} initialStatus="answered" />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getAllByRole('region', { name: 'Questions' })).toHaveLength(6)
    await expect(canvas.getAllByRole('tablist')).toHaveLength(5)
    await expect(canvas.getByRole('alert')).toHaveTextContent(/could not be sent/)
    await expect(canvas.getAllByText('Skipped').length).toBeGreaterThan(0)
  },
}

/** The model's account needs a sign-in: to do, under way in the browser, and after a failed attempt. */
export const ModelSignInStates: Story = {
  decorators: [narrow],
  render: () => (
    <div className="flex flex-col gap-4">
      <ModelSignInCard signIn={{ account: 'ChatGPT', status: 'required' }} onSignIn={() => {}} />
      <ModelSignInCard signIn={{ account: 'ChatGPT', status: 'pending' }} onSignIn={() => {}} />
      <ModelSignInCard signIn={{ account: 'ChatGPT', status: 'required', error: 'Sign-in did not complete' }} onSignIn={() => {}} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findAllByRole('button', { name: 'Continue with ChatGPT' })).toHaveLength(2)
    await expect(canvas.getByRole('alert')).toHaveTextContent(/did not complete/)
  },
}

/** Orchestrator down: the send fails and becomes an error turn; the prompt stays in the log. */
export const DrawerBackendError: Story = {
  parameters: {
    mockApi: {
      '/messages': { status: 500, body: { detail: 'Agent orchestrator unavailable' } },
      '/api/v1/agent/conversations': conversation,
    },
  },
  render: drawer({ seeded: messages }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByLabelText('Agent message input'), 'Rerun with a 2 °C band')
    await userEvent.click(canvas.getByRole('button', { name: /send message/i }))
    await expect(await canvas.findByText(/could not answer/i)).toBeInTheDocument()
  },
}

/* ── Interactions ───────────────────────────────────────────────────── */

/** Opening the thought row expands the reasoning summary. */
export const ThoughtRowToggle: Story = {
  decorators: [narrow],
  render: () => <AgentTurn message={messageWithReasoning} />,
  play: async ({ canvasElement }) => {
    const toggle = within(canvasElement).getByRole('button', { name: /thought for 12s/i })
    await userEvent.click(toggle)
    await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  },
}

/** The model menu lists what the host offers. */
export const ComposerModelOpen: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi },
  render: () => <Composer model={codexModel} />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Model: 6 Sol' }))
    const body = within(document.body)
    await expect(await body.findByRole('menuitemradio', { name: /6 Sol/ })).toHaveAttribute('aria-checked', 'true')
  },
}

const setModel = fn(async () => {})

/** An effort is picked from its own menu; the menu closes and the host is told. */
export const ComposerEffortPicked: Story = {
  decorators: [narrow],
  render: function EffortPicked() {
    const [store] = useState(() => createSeededStore({ model: codexModel }))
    const [source] = useState(() => ({ ...fixtureSource([]), setModel }))
    return (
      <AgentProvider store={store} source={source}>
        <AgentComposer />
      </AgentProvider>
    )
  },
  play: async ({ canvasElement }) => {
    setModel.mockClear()
    await userEvent.click(within(canvasElement).getByRole('button', { name: /^Effort/ }))
    const body = within(document.body)
    await userEvent.click(await body.findByRole('menuitemradio', { name: /^Extra high/ }))
    await waitFor(() => expect(setModel).toHaveBeenCalledWith('gpt-6-sol', 'xhigh'))
    await waitFor(() => expect(body.queryByRole('menu')).toBeNull())
  },
}

/** Without a list (not signed in, still loading, one fixed model) the model is only named. */
export const ComposerModelFixed: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi },
  render: () => <Composer model={{ id: 'default', name: 'Codex', provider: 'codex', options: [] }} />,
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText('Codex')).toBeInTheDocument()
    await expect(within(canvasElement).queryByRole('button', { name: /Model/ })).toBeNull()
  },
}

/** The ring opens the count the agent reported for this conversation. */
export const ComposerContextOpen: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi },
  render: () => <Composer model={codexModel} context={{ tokens: 48_200, contextWindow: 272_000 }} />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Context: 18% used' }))
    await expect(await within(document.body).findByText('48,200 of 272,000 tokens')).toBeVisible()
  },
}

/** Nearly full: the ring and its text turn red. */
export const ComposerContextNearlyFull: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi },
  render: () => <Composer model={codexModel} context={{ tokens: 252_000, contextWindow: 272_000 }} />,
}

const send: Story['play'] = async ({ canvasElement }) => {
  const canvas = within(canvasElement)
  await userEvent.type(canvas.getByLabelText('Agent message input'), 'Add a 1 MWh BESS scenario for Uppsala Solby')
  await userEvent.click(canvas.getByRole('button', { name: /send message/i }))
}

export const ComposerSent: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi },
  render: () => <Composer />,
  play: send,
}

export const ComposerSending: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi, apiPending: true },
  render: () => <Composer />,
  play: send,
}

export const ComposerSendFailed: Story = {
  decorators: [narrow],
  parameters: {
    mockApi: {
      '/messages': { status: 500, body: { detail: 'Agent orchestrator unavailable' } },
      '/api/v1/agent/conversations': conversation,
    },
  },
  render: () => <Composer />,
  play: send,
}

/** Composer bound to a fixture source and a store already inside a turn (`agent_start`). */
function WorkingComposer({ source, store }: { source: ReturnType<typeof fixtureSource>; store: AgentStore }) {
  return (
    <AgentProvider source={source} store={store}>
      <ComposerFrame />
    </AgentProvider>
  )
}

function workingStore() {
  const store = new AgentStore()
  store.apply({ t: 'event', event: { type: 'agent_start' } })
  return store
}

const stopSource = fixtureSource([])

/** While the agent works on an abortable source, send turns into Stop. */
export const ComposerStop: Story = {
  decorators: [narrow],
  render: () => <WorkingComposer source={stopSource} store={workingStore()} />,
  play: async ({ canvasElement }) => {
    stopSource.calls.length = 0
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(stopSource.calls.map(c => c.method)).toContain('abort'))
  },
}

const imeSource = fixtureSource([])

/** Enter confirms a Vietnamese Telex composition instead of sending; the next Enter sends. */
export const ComposerIme: Story = {
  decorators: [narrow],
  render: () => <WorkingComposer source={imeSource} store={new AgentStore()} />,
  play: async ({ canvasElement }) => {
    imeSource.calls.length = 0
    const input = within(canvasElement).getByLabelText('Agent message input')
    input.focus()
    input.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }))
    await userEvent.keyboard('Them kich ban pin')
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 229, isComposing: true, bubbles: true, cancelable: true }))
    input.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: 'Thêm kịch bản pin' }))
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 13, bubbles: true, cancelable: true }))
    await expect(imeSource.calls.filter(c => c.method === 'prompt')).toHaveLength(0)
    await new Promise(r => setTimeout(r, 10))
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(imeSource.calls).toContainEqual({ method: 'prompt', args: ['Them kich ban pin'] }))
  },
}

const queuedSource = fixtureSource([])
const queuedStore = workingStore()

/** Follow-ups typed mid-turn queue as chips; after `agent_end` the oldest remaining one is sent. */
export const ComposerQueued: Story = {
  decorators: [narrow],
  render: () => <WorkingComposer source={queuedSource} store={queuedStore} />,
  play: async ({ canvasElement }) => {
    queuedSource.calls.length = 0
    const canvas = within(canvasElement)
    const input = canvas.getByLabelText('Agent message input')
    await userEvent.type(input, 'Add a heat pump scenario{Enter}')
    await userEvent.type(input, 'Use 2025 day-ahead prices{Enter}')
    await expect(canvas.getByText('2 queued')).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('button', { name: 'Remove queued message: Add a heat pump scenario' }))
    await expect(canvas.getByText('1 queued')).toBeInTheDocument()
    await expect(queuedStore.getSnapshot().queuedCount).toBe(1)
    queuedStore.apply({ t: 'event', event: { type: 'agent_end' } })
    await waitFor(() => expect(queuedSource.calls).toContainEqual({ method: 'prompt', args: ['Use 2025 day-ahead prices'] }))
    await waitFor(() => expect(canvas.queryByText(/queued/)).toBeNull())
  },
}

const pausedSource = fixtureSource([])
const pausedStore = workingStore()

/** A failed turn pauses the queue; Send next resumes it one message at a time. */
export const ComposerQueuePaused: Story = {
  decorators: [narrow],
  render: () => <WorkingComposer source={pausedSource} store={pausedStore} />,
  play: async ({ canvasElement }) => {
    pausedSource.calls.length = 0
    const canvas = within(canvasElement)
    const input = canvas.getByLabelText('Agent message input')
    await userEvent.type(input, 'Add a heat pump scenario{Enter}')
    pausedStore.apply({
      t: 'event',
      event: {
        type: 'message_end',
        message: { role: 'assistant', id: 'turn_failed', content: [], stopReason: 'error', timestamp: 0 },
      },
    })
    pausedStore.apply({ t: 'event', event: { type: 'agent_end' } })
    await expect(await canvas.findByText('Queue paused')).toBeInTheDocument()
    await expect(pausedSource.calls.some(c => c.method === 'prompt')).toBe(false)
    await userEvent.click(canvas.getByRole('button', { name: 'Send next' }))
    await waitFor(() => expect(pausedSource.calls).toContainEqual({ method: 'prompt', args: ['Add a heat pump scenario'] }))
  },
}

type InputCardsStory = StoryObj<ComponentProps<typeof StructuredInputCards>>

/** Picking another service in the drop-down commits it. */
export const InputCardPickOption: InputCardsStory = {
  decorators: [narrow],
  args: { cards, fieldOptions, onCardUpdate: fn() },
  render: args => <StructuredInputCards {...args} />,
  play: async ({ canvasElement, args }) => {
    await userEvent.click(within(canvasElement).getByRole('combobox', { name: 'Edit service' }))
    await userEvent.click(await within(document.body).findByRole('option', { name: 'Forecasting' }))
    await expect(args.onCardUpdate).toHaveBeenCalledWith('service', 'forecasting')
  },
}

/** Numeric fields edit as numbers with their unit. */
export const InputCardEditNumber: InputCardsStory = {
  decorators: [narrow],
  args: { cards, fieldOptions, onCardUpdate: fn() },
  render: args => <StructuredInputCards {...args} />,
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: /edit grid_limit_kw/i }))
    const input = canvas.getByRole('spinbutton', { name: 'Edit grid_limit_kw' })
    await userEvent.clear(input)
    await userEvent.type(input, '700{Enter}')
    await expect(args.onCardUpdate).toHaveBeenCalledWith('grid_limit_kw', 700)
  },
}

/** Approve calls the approve-and-run handler once. */
export const PlanApprove: StoryObj<ComponentProps<typeof PlanReviewCard>> = {
  decorators: [narrow],
  args: { plan: proposedPlan, cards: confirmedCards, onApprove: fn() },
  render: args => <PlanReviewCard {...args} />,
  play: async ({ canvasElement, args }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Approve' }))
    await expect(args.onApprove).toHaveBeenCalledTimes(1)
  },
}

/** Invalid or unavailable inputs block approval, matching the server's `validate_plan_inputs`. */
export const PlanApproveBlocked: StoryObj<ComponentProps<typeof PlanReviewCard>> = {
  decorators: [narrow],
  args: { plan: proposedPlan, cards, onApprove: fn() },
  render: args => <PlanReviewCard {...args} />,
  play: async ({ canvasElement, args }) => {
    const approve = within(canvasElement).getByRole('button', { name: 'Approve' })
    await expect(approve).toBeDisabled()
    await expect(approve).toHaveAccessibleDescription(/price_signal/)
    await userEvent.click(approve, { pointerEventsCheck: 0 })
    await expect(args.onApprove).not.toHaveBeenCalled()
  },
}


type SpecialistStory = StoryObj<ComponentProps<typeof AgentsPanel>>

const expandSpecialists: SpecialistStory['play'] = async ({ canvasElement }) => {
  await userEvent.click(within(canvasElement).getByRole('button', { name: /specialist activity/i }))
}

export const SpecialistExpand: SpecialistStory = {
  decorators: [narrow],
  args: { events: specialistEvents, onCancel: fn() },
  render: args => <AgentsPanel {...args} />,
  play: expandSpecialists,
}

export const SpecialistAllCompleted: SpecialistStory = {
  decorators: [narrow],
  args: { events: allCompletedEvents, onCancel: fn() },
  render: args => <AgentsPanel {...args} />,
  play: expandSpecialists,
}

/** A focused composer keeps its quiet frame: no hover overlay, no focus ring. */
export const ComposerFocused: Story = {
  decorators: [narrow],
  parameters: { mockApi: composerApi },
  render: () => <Composer />,
  play: async ({ canvasElement }) => {
    const input = within(canvasElement).getByLabelText('Agent message input')
    await userEvent.click(input)
    await expect(input).toHaveFocus()
  },
}

/** The price signal edits through a drop-down of market price sources. */
export const InputCardPriceSignal: InputCardsStory = {
  decorators: [narrow],
  args: { cards, fieldOptions, onCardUpdate: fn() },
  render: args => <StructuredInputCards {...args} />,
  play: async ({ canvasElement, args }) => {
    await userEvent.click(within(canvasElement).getByRole('combobox', { name: 'Edit price_signal' }))
    await userEvent.click(await within(document.body).findByRole('option', { name: 'Imbalance' }))
    await expect(args.onCardUpdate).toHaveBeenCalledWith('price_signal', 'imbalance')
  },
}

/** Opening a tool call shows its arguments; the Result tab swaps in the result. */
export const ToolCallOpen: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView {...toolSuccess} />
      <ToolView {...toolFailure} />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const row = canvas.getByRole('button', { name: 'Tool call: run_experiment (Success)' })
    await userEvent.click(row)
    await expect(row).toHaveAttribute('aria-expanded', 'true')
    await userEvent.click(canvas.getByRole('tab', { name: 'Result' }))
    await expect(canvasElement.textContent).toContain('"status": "queued"')
  },
}

/** Opening a section low in the chat log scrolls it into view. */
export const ExpandScrollsIntoView: Story = {
  decorators: [narrow],
  render: () => (
    <div data-testid="chat-log" className="h-64 overflow-y-auto rounded-lg border border-(--border-default) p-4">
      <div className="flex flex-col gap-4">
        {messages.map(m => (
          <AgentTurn key={m.id} message={m} />
        ))}
        <AgentsPanel events={allCompletedEvents} />
      </div>
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const log = canvas.getByTestId('chat-log')
    const toggle = canvas.getByRole('button', { name: /specialist activity/i })
    toggle.scrollIntoView({ block: 'end' })
    const before = log.scrollTop
    await userEvent.click(toggle)
    await waitFor(() => expect(log.scrollTop).toBeGreaterThan(before))
  },
}


/* ── Markdown ───────────────────────────────────────────────────────── */

/** Hostile Markdown renders inert: raw HTML escaped, unsafe links dropped. */
export const MarkdownHostile: Story = {
  decorators: [narrow],
  render: () => (
    <AgentMarkdown
      className="agent-md-hostile"
      text={[
        'Raw: <script>alert(1)</script> <img src=x onerror=alert(1)>',
        '',
        '[js](javascript:alert(1)) [data](data:text/html,x) [ok](https://example.com)',
      ].join('\n')}
    />
  ),
  play: async ({ canvasElement }) => {
    const root = canvasElement.querySelector('.agent-md-hostile')!
    await expect(root.querySelector('script, img')).toBeNull()
    await expect(root.textContent).toContain('<script>alert(1)</script>')
    const links = [...root.querySelectorAll('a')]
    await expect(links.map(a => a.getAttribute('href'))).toEqual(['https://example.com'])
    await expect(links[0]).toHaveAttribute('rel', 'noopener noreferrer')
  },
}

/** GFM table in agent text. */
export const MarkdownTable: Story = {
  decorators: [narrow],
  render: () => (
    <AgentMarkdown
      text={'Day-ahead schedule:\n\n| Asset | Hour | kW |\n| --- | --- | ---: |\n| PV | 12:00 | 42 |\n| BESS | 18:00 | -15 |'}
    />
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('table')).toBeInTheDocument()
    await expect(canvas.getAllByRole('columnheader')).toHaveLength(3)
    await expect(canvas.getByRole('cell', { name: 'BESS' })).toBeInTheDocument()
  },
}

const dispatchRead: ToolResultMessage = {
  role: 'toolResult',
  id: 'r-dispatch',
  toolCallId: 'call-dispatch',
  toolName: 'get_experiment',
  content: [],
  isError: false,
  timestamp: 0,
  details: {
    outcome: 'ok',
    data: {
      experiment_id: 40,
      name: 'Winter day',
      dispatch: {
        peak_import_kw: 14.268,
        peak_import_at: '18:15',
        period_minutes: 60,
        periods: Array.from({ length: 24 }, (_, hour) => {
          const demand = 3 + 9 * Math.exp(-((hour - 18.5) ** 2) / 6)
          const solar = Math.max(0, 1.2 * Math.sin(((hour - 8) / 9) * Math.PI))
          const charge = hour >= 2 && hour <= 5 ? 1.6 : 0
          const discharge = hour >= 17 && hour <= 19 ? 2.4 : 0
          return {
            from: `${String(hour).padStart(2, '0')}:00`,
            demand_kw: demand,
            pv_kw: solar,
            battery_charge_kw: charge,
            battery_discharge_kw: discharge,
            grid_import_kw: Math.max(0, demand - solar + charge - discharge),
            grid_export_kw: 0,
          }
        }),
      },
    },
  },
}

/** Every part the agent can draw in an answer, between its text. */
export const AnswerInterface: Story = {
  decorators: [narrow],
  render: () => (
    <ToolResultsContext.Provider value={new Map([[dispatchRead.toolCallId, dispatchRead]])}>
      <AgentMarkdown
        text={[
          'The site bought **97.8 kWh** and its peak did not move: the batteries are empty before the evening starts.',
          '',
          '```openui-lang',
          'root = View([figures, chart, shares, prices, risk])',
          'figures = Stats([bought, peak, solar])',
          'bought = Stat("Grid import", 97.7775, "kWh")',
          'peak = Stat("Highest import", 14.2683, "kW", "at 18:15")',
          'solar = Stat("Own solar used", 100, "%")',
          'chart = Dispatch(40)',
          'shares = Bars("Demand per building", "kWh", [{name: "Building 3", value: 41.2, highlight: true}, {name: "Building 7", value: 30.4}, {name: "Building 1", value: 18.9}])',
          'prices = Lines("Import price", "€/MWh", ["00:00", "06:00", "12:00", "18:00", "23:00"], [{name: "Price", values: [62, 81, 74, 128, 70]}])',
          'risk = Callout("warning", "The peak is not limited", "Without a peak price the batteries follow the energy price only.")',
          '```',
          '',
          'The batteries charge at night, when power is cheapest.',
          '',
          '```openui-lang',
          'root = View([next])',
          'next = FollowUps(["Which building causes the peak?", "Compare EXP-40 with my other runs"])',
          '```',
        ].join('\n')}
      />
    </ToolResultsContext.Provider>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByRole('slider', { name: 'Dispatch of EXP-40, 00:00 to 23:00' })).toBeInTheDocument()
    const dispatch = canvas.getByRole('region', { name: 'Dispatch of EXP-40' })
    const height = dispatch.getBoundingClientRect().height
    await userEvent.hover(canvas.getByRole('slider', { name: 'Dispatch of EXP-40, 00:00 to 23:00' }))
    await expect(within(dispatch).getAllByText(/^-?\d+\.\d$/)).toHaveLength(4)
    await expect(dispatch.getBoundingClientRect().height).toBe(height)
    await expect(canvas.getByRole('note')).toHaveTextContent('The peak is not limited')
    await expect(canvas.getByRole('list', { name: 'Follow-up questions' })).toBeInTheDocument()
    await expect(canvasElement.textContent).not.toContain('View(')
  },
}

/* ── Store replay ───────────────────────────────────────────────────── */

function StoreReplayDemo() {
  const [store] = useState(() => new AgentStore())
  const [step, setStep] = useState(0)
  const snapshot = useAgentStore(s => s, store)
  const frame = streamedTurnScript[step]?.frame
  const json = JSON.stringify(snapshot, (_key, value) => (value instanceof Map ? Object.fromEntries(value) : value), 2)
  return (
    <div className="flex flex-col gap-4 p-4">
      <div className="flex items-center gap-3">
        <Button
          size="sm"
          disabled={!frame}
          onClick={() => {
            if (!frame) return
            store.applyFrameForTest(frame)
            setStep(step + 1)
          }}
        >
          Next frame
        </Button>
        <Text size="sm" tone="soft" aria-live="polite">
          {`Frame ${step} of ${streamedTurnScript.length}`}
          {frame ? `, next: ${frame.t === 'event' ? frame.event.type : frame.t === 'ems' ? `ems:${frame.kind}` : frame.t}` : ', done'}
        </Text>
      </div>
      <CodeBlock code={json} language="json" filename="AgentSnapshot" data-testid="snapshot-json" />
    </div>
  )
}

/** Applies the fixture frame script one frame at a time; the panel shows the store snapshot after each commit. */
export const StoreReplay: Story = {
  render: () => <StoreReplayDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const next = canvas.getByRole('button', { name: 'Next frame' })
    for (let i = 0; i < 4; i++) await userEvent.click(next)
    await waitFor(() => expect(canvas.getByTestId('snapshot-json').textContent).toContain('I will check the'))
    for (let i = 4; i < streamedTurnScript.length; i++) await userEvent.click(next)
    await expect(next).toBeDisabled()
    const text = canvas.getByTestId('snapshot-json').textContent ?? ''
    await expect(text).toContain('Which battery capacity should I assume?')
    await expect(text).toContain('"working": false')
  },
}

/* ── Transcript (F4) ────────────────────────────────────────────────── */

/** A longer reply arrives in uneven bursts; the drawer reveals it at a steady pace. */
function DrawerStreamingDemo() {
  const [store] = useState(() => new AgentStore())
  const [source] = useState(() => fixtureSource(realisticStreamScript))
  return (
    <AgentProvider store={store} source={source} initialOpen>
      <AgentDrawer />
    </AgentProvider>
  )
}

export const DrawerStreaming: Story = {
  render: () => <DrawerStreamingDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await waitFor(() => expect(canvasElement.querySelector('[data-role="assistant"] ol li')).not.toBeNull(), { timeout: 8000 })
    await expect(canvas.getByRole('status', { name: 'Working…' })).toBeInTheDocument()
    await waitFor(
      () => expect(canvasElement.querySelector('[data-role="assistant"]')).toHaveTextContent(/peak-import difference comes from the strategy alone/),
      { timeout: 8000 },
    )
    const turn = canvasElement.querySelector('[data-role="assistant"]')!
    await expect(turn.querySelector('strong')?.textContent).toBe('Amsterdam-Noord')
    await waitFor(() => expect(canvas.queryByRole('status', { name: 'Working…' })).toBeNull(), { timeout: 8000 })
  },
}

const forecastRun = {
  experiment_id: 900,
  status: 'completed',
  model_used: 'tft',
  horizon_hours: 40,
  scored_rows: 720,
  verdict: 'better',
  model_mae: 4180.4,
  baseline_mae: 4520.1,
  mae_delta_pct: -7.5,
}

/** The hourly series behind the run, as the results API returns it. */
const forecastRows = Array.from({ length: 24 * 8 }, (_, i) => {
  const actual = 42_000 + 14_000 * Math.sin((((i % 24) - 7) / 12) * Math.PI)
  return { timestamp: new Date(Date.UTC(2025, 0, 23, i)).toISOString(), actual, forecasted: actual + 2_400 * Math.sin(i / 5) }
})

/** A finished forecast: the steps fold under one line, and the run is a card with its own numbers and series. */
export const DrawerForecastResult: Story = {
  parameters: { mockApi: { '/experiments/900/results': { forecastRows, chartData: [], kpis: [], ganttRows: [] } } },
  render: function ForecastResult() {
    const [store] = useState(() => {
      const s = new AgentStore()
      s.applyFrameForTest({
        t: 'snapshot',
        conversation: null,
        working: false,
        activeTools: [],
        entries: [
          { type: 'message', id: 'f1', message: { role: 'user', id: 'f1', content: 'How good is my forecast?', timestamp: 1_000 } },
          {
            type: 'message',
            id: 'f2',
            message: {
              role: 'assistant',
              id: 'f2',
              content: [{ type: 'toolCall', id: 'call_f', name: 'forecast_pipeline', arguments: { task_id: 7, milestone: 'M1' } }],
              stopReason: 'toolUse',
              timestamp: 2_000,
            },
          },
          {
            type: 'message',
            id: 'f3',
            message: {
              role: 'toolResult',
              id: 'f3',
              toolCallId: 'call_f',
              toolName: 'forecast_pipeline',
              content: [{ type: 'text', text: 'ok' }],
              details: { outcome: 'ok', data: forecastRun },
              isError: false,
              timestamp: 6_000,
            },
          },
          {
            type: 'message',
            id: 'f4',
            message: {
              role: 'assistant',
              id: 'f4',
              content: [{ type: 'text', text: 'It beats the nomination by 7.5%.' }],
              stopReason: 'stop',
              timestamp: 10_000,
            },
          },
        ],
      })
      return s
    })
    const [source] = useState(() => fixtureSource([]))
    return (
      <AgentProvider store={store} source={source} initialOpen>
        <AgentDrawer />
      </AgentProvider>
    )
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const card = within(await canvas.findByRole('region', { name: 'Forecast run 900' }))
    await waitFor(() => expect(card.getByText('Measured')).toBeInTheDocument())
    await expect(canvas.getByRole('button', { name: 'Worked for 9s · 1 step' })).toHaveAttribute('aria-expanded', 'false')
  },
}

function DrawerStreamingPauseDemo() {
  const [store] = useState(() => new AgentStore())
  const [source] = useState(() => fixtureSource(pausedStreamScript))
  return (
    <AgentProvider store={store} source={source} initialOpen>
      <AgentDrawer />
    </AgentProvider>
  )
}

/** The reply stalls for 1.5s after the first list item: the working mark stays under the text, then leaves at the end. */
export const DrawerStreamingPause: Story = {
  render: () => <DrawerStreamingPauseDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await waitFor(() => expect(canvasElement.querySelector('[data-role="assistant"] ol li')).not.toBeNull(), { timeout: 8000 })
    await expect(canvas.getByRole('status', { name: 'Working…' })).toBeVisible()
    await waitFor(() => expect(canvas.queryByRole('status', { name: 'Working…' })).toBeNull(), { timeout: 10000 })
  },
}

/** 2000 entries; only the last 100 mount; Show earlier adds another 100. */
function DrawerLongSessionDemo() {
  const [store] = useState(() => {
    const s = new AgentStore()
    const entries = Array.from({ length: 2000 }, (_, i) => {
      const role = i % 2 === 0 ? ('user' as const) : ('assistant' as const)
      const id = `msg_long_${i}`
      if (role === 'user') {
        return {
          type: 'message' as const,
          id,
          message: { role, id, content: `User turn ${i}`, timestamp: i },
        }
      }
      return {
        type: 'message' as const,
        id,
        message: {
          role,
          id,
          content: [{ type: 'text' as const, text: `Assistant turn ${i}` }],
          stopReason: 'stop' as const,
          timestamp: i,
        },
      }
    })
    s.applyFrameForTest({
      t: 'snapshot',
      conversation,
      entries,
      working: false,
      activeTools: [],
    })
    return s
  })
  return (
    <AgentProvider store={store} initialOpen initialConversationId={conversation.id}>
      <AgentDrawer />
    </AgentProvider>
  )
}

export const DrawerLongSession: Story = {
  render: () => <DrawerLongSessionDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await waitFor(() => expect(canvasElement.querySelectorAll('[data-slot=agent-entry]').length).toBe(100))
    await expect(canvas.queryByText('User turn 0')).not.toBeInTheDocument()
    await expect(canvas.getByText('Assistant turn 1999')).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('button', { name: 'Show earlier' }))
    await waitFor(() => expect(canvasElement.querySelectorAll('[data-slot=agent-entry]').length).toBe(200))
  },
}

/** Stop-reason chips for error and aborted assistant turns. */
function DrawerStopReasonDemo() {
  const [store] = useState(() => {
    const s = new AgentStore()
    s.applyFrameForTest({
      t: 'snapshot',
      conversation,
      entries: [
        {
          type: 'message',
          id: 'msg_err',
          message: {
            role: 'assistant',
            id: 'msg_err',
            content: [{ type: 'text', text: 'The solver hit an infeasible region.' }],
            stopReason: 'error',
            errorMessage: 'HiGHS infeasible',
            timestamp: 1,
          },
        },
        {
          type: 'message',
          id: 'msg_aborted',
          message: {
            role: 'assistant',
            id: 'msg_aborted',
            content: [{ type: 'text', text: 'Stopped before finishing the plan.' }],
            stopReason: 'aborted',
            timestamp: 2,
          },
        },
        {
          type: 'message',
          id: 'msg_len',
          message: {
            role: 'assistant',
            id: 'msg_len',
            content: [{ type: 'text', text: 'Reply truncated by the model limit.' }],
            stopReason: 'length',
            timestamp: 3,
          },
        },
      ],
      working: false,
      activeTools: [],
    })
    return s
  })
  return (
    <AgentProvider store={store} initialOpen initialConversationId={conversation.id}>
      <AgentDrawer />
    </AgentProvider>
  )
}

export const DrawerStopReason: Story = {
  render: () => <DrawerStopReasonDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('Failed')).toBeInTheDocument()
    await expect(canvas.getByText('Stopped')).toBeInTheDocument()
    await expect(canvas.getByText('Cut off at the length limit')).toBeInTheDocument()
    await expect(canvas.getByText('HiGHS infeasible')).toBeInTheDocument()
    await expect(canvasElement.querySelectorAll('[data-slot=stop-chip]')).toHaveLength(3)
  },
}

/** toolCall block paired with its toolResult row inside the assistant turn. */
function DrawerToolPairedDemo() {
  const [store] = useState(() => {
    const s = new AgentStore()
    s.applyFrameForTest({
      t: 'snapshot',
      conversation,
      entries: [
        {
          type: 'message',
          id: 'msg_u',
          message: { role: 'user', id: 'msg_u', content: 'Inspect the workspace datasets.', timestamp: 1 },
        },
        {
          type: 'message',
          id: 'msg_a',
          message: {
            role: 'assistant',
            id: 'msg_a',
            content: [
              { type: 'text', text: 'Checking datasets now.' },
              { type: 'toolCall', id: 'call_pair', name: 'dataset_inspect', arguments: { workspace_id: 4 } },
            ],
            stopReason: 'toolUse',
            timestamp: 2,
          },
        },
        {
          type: 'message',
          id: 'msg_tr',
          message: {
            role: 'toolResult',
            id: 'msg_tr',
            toolCallId: 'call_pair',
            toolName: 'dataset_inspect',
            content: [{ type: 'text', text: '3 datasets' }],
            details: {
              arguments: { workspace_id: 4 },
              result: { datasets: 3 },
              duration_s: 0.12,
            },
            isError: false,
            timestamp: 3,
          },
        },
      ],
      working: false,
      activeTools: [],
    })
    return s
  })
  return (
    <AgentProvider store={store} initialOpen initialConversationId={conversation.id}>
      <AgentDrawer />
    </AgentProvider>
  )
}

export const DrawerToolPaired: Story = {
  render: () => <DrawerToolPairedDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('Checking datasets now.')).toBeInTheDocument()
    const tool = canvas.getByRole('button', { name: /tool call: dataset_inspect \(success\)/i })
    await expect(tool).toBeInTheDocument()
    // toolResult is paired into the assistant body — not a separate orphan row.
    await expect(canvasElement.querySelectorAll('[data-slot=agent-entry]')).toHaveLength(2)
  },
}

/* ── Tool-render registry (F5) ──────────────────────────────────────── */

const PARTIAL_LINES = [
  'loading environment 12 (4 assets)',
  'building MILP: 96 steps × 4 assets',
  'solver: HiGHS 1.7, presolve removed 312 rows',
  'iteration 40: gap 4.1%',
  'iteration 80: gap 0.8%',
  'optimal: peak 512 kW (baseline 630 kW)',
]

function ToolRunningDemo() {
  const [lines, setLines] = useState(1)
  useEffect(() => {
    if (lines >= PARTIAL_LINES.length) return
    const timer = setTimeout(() => setLines(n => n + 1), 400)
    return () => clearTimeout(timer)
  }, [lines])
  return (
    <ToolCallList>
      <ToolView
        name="run_experiment"
        args={runArgs}
        running
        intent="Run the MILP baseline on the approved plan"
        partialResult={PARTIAL_LINES.slice(0, lines).join('\n')}
      />
    </ToolCallList>
  )
}

/** Running tool: pulsing glyph, partial output tail streams under the row. */
export const ToolRunning: Story = {
  decorators: [narrow],
  render: () => <ToolRunningDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('button', { name: 'Tool call: run_experiment (Running)' })).toBeInTheDocument()
    await waitFor(() => expect(canvasElement.querySelector('[data-slot=tool-partial]')?.textContent).toContain('optimal: peak 512 kW'), {
      timeout: 4000,
    })
  },
}

/** Failed tool: user-safe error and error code, never the raw payload. */
export const ToolError: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView {...toolFailure} defaultOpen />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('button', { name: 'Tool call: get_explanation_artifact (Failed)' })).toBeInTheDocument()
    await expect(canvas.getByText(/PermissionError/)).toBeInTheDocument()
  },
}

/** `run_experiment` body reuses RunProgressCard; the summary carries the run id. */
export const ToolRunExperiment: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView {...toolSuccess} defaultOpen host={{ openRun: fn() }} />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText(/optimisation · algos\[1\] · run #1042/)).toBeInTheDocument()
    await expect(canvas.getByRole('status', { name: 'Run 1042 Queued' })).toBeInTheDocument()
  },
}

const OUTCOME_CASES = [
  { outcome: 'ok', hint: undefined },
  { outcome: 'blocked', hint: 'Plan not approved yet.' },
  { outcome: 'infeasible', hint: 'Grid limit 300 kW is below the base load.' },
  { outcome: 'not_found', hint: 'Nothing the user can see has this id.' },
  { outcome: 'refused', hint: 'Give both test_start and test_end, or neither.' },
  { outcome: 'failed', hint: 'Solver timed out after 120 s.' },
  { outcome: 'not_better_than_baseline', hint: 'Peak 631 kW vs baseline 630 kW.' },
] as const

/** Every envelope outcome: ok → done, failed → failed, the rest → warning + chip. */
export const ToolOutcomes: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      {OUTCOME_CASES.map(({ outcome, hint }) => (
        <ToolView
          key={outcome}
          name="forecast_pipeline"
          args={{ task_id: 7, milestone: 'M1' }}
          result={{ content: [], isError: outcome === 'failed', details: { outcome, data: {}, hint, duration_s: 3.4 } }}
        />
      ))}
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    for (const label of ['Success', 'Blocked', 'Infeasible', 'Not found', 'Request refused', 'Failed', 'Not better than baseline']) {
      await expect(canvas.getByRole('button', { name: `Tool call: forecast_pipeline (${label})` })).toBeInTheDocument()
    }
    await expect(canvas.getByText('not better than baseline')).toBeInTheDocument()
  },
}

/** Unregistered tool name falls back to the generic key=value digest + JSON body. */
export const ToolUnknownFallback: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView
        name="unregistered_tool"
        args={{ dataset: 'pv_bengtsfors_2025', rows: 35040 }}
        result={{ content: [{ type: 'text', text: '15-min resolution' }], isError: false, details: { result: { resolution: '15min' }, duration_s: 0.08 } }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('dataset=pv_bengtsfors_2025, rows=35040')).toBeInTheDocument()
    await expect(canvas.getByRole('tab', { name: 'Args' })).toBeInTheDocument()
  },
}

/** Arguments / details with the wrong JSON shape render an "invalid" marker, never throw. */
export const ToolInvalidArgs: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView name="run_experiment" args={{ service: 7, algorithm_ids: 'milp_highs' }} running />
      <ToolView
        name="plan_propose"
        args={{}}
        result={{ content: [], isError: false, details: { outcome: 'ok', data: { plan: { version: 'three' } } } }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    await expect(canvasElement.querySelectorAll('[data-slot=tool-invalid]').length).toBeGreaterThanOrEqual(2)
  },
}

/** EMS renderers: plan (read-only), inputs (read-only), plan diff. */
export const ToolEmsRenderers: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView
        name="plan_propose"
        args={{}}
        result={{ content: [], isError: false, details: { outcome: 'ok', data: { plan: proposedPlan, cards: confirmedCards } } }}
        defaultOpen
      />
      <ToolView
        name="collect_inputs"
        args={{}}
        result={{ content: [], isError: false, details: { outcome: 'ok', data: { cards } } }}
        defaultOpen
      />
      <ToolView
        name="plan_diff"
        args={{ from_version: 2, to_version: 3 }}
        result={{ content: [], isError: false, details: { outcome: 'ok', data: { diff: planRevisionDiff, additions: 2, deletions: 1, path: 'Plan v3' } } }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.queryByRole('button', { name: /approve/i })).not.toBeInTheDocument()
    await expect(canvas.queryByRole('button', { name: /^edit /i })).not.toBeInTheDocument()
    await expect(canvas.getByText('+2 −1')).toBeInTheDocument()
  },
}

const specialistPanelSnapshots: SpecialistSnapshot[] = [
  {
    id: 'forecast_load',
    taskName: 'forecast_load',
    status: 'completed',
    purpose: 'Forecast July electricity demand (LightGBM, MAPE target < 8%)',
    summary: 'MAPE 6.4% on hold-out week; peak 598 kW on Jul 24.',
    startedAt: '2026-09-22T08:20:06Z',
    finishedAt: '2026-09-22T08:20:41Z',
    usage: { tokens: 1800, cost: 0.03, durationMs: 35000 },
  },
  {
    id: 'forecast_pv',
    taskName: 'forecast_pv',
    status: 'running',
    purpose: 'Forecast PV output for 450 kWp from KNMI irradiance',
    startedAt: '2026-09-22T08:20:06Z',
    usage: { tokens: 940, cost: 0.015 },
  },
  {
    id: 'optimize_milp',
    taskName: 'optimize_milp',
    status: 'retrying',
    attempt: 2,
    purpose: 'Solve MILP dispatch with HiGHS',
    startedAt: '2026-09-22T08:20:44Z',
  },
  {
    id: 'optimize_baseline',
    taskName: 'optimize_baseline',
    status: 'failed',
    purpose: 'Run rule-based SoC dispatch baseline',
    error: 'Solver timeout after 300 s (gap 2.1%)',
    startedAt: '2026-09-22T08:20:44Z',
    finishedAt: '2026-09-22T08:25:44Z',
  },
]

/** Reshaped specialists panel (omp AgentsPanel model): running, completed, failed, retrying with detail view drill-down. */
export const SpecialistPanel: StoryObj<ComponentProps<typeof AgentsPanel>> = {
  decorators: [narrow],
  args: {
    agents: specialistPanelSnapshots,
    defaultExpanded: true,
    onCancel: fn(),
  },
  render: args => <AgentsPanel {...args} />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    // 1. Verify all 4 specialist statuses are rendered in list mode
    await expect(canvas.getByText('forecast_load')).toBeInTheDocument()
    await expect(canvas.getByText('forecast_pv')).toBeInTheDocument()
    await expect(canvas.getByText('optimize_milp')).toBeInTheDocument()
    await expect(canvas.getByText('optimize_baseline')).toBeInTheDocument()
    await expect(canvas.getByText('running')).toBeInTheDocument()
    await expect(canvas.getAllByText('completed')[0]).toBeInTheDocument()
    await expect(canvas.getByText('retrying')).toBeInTheDocument()
    await expect(canvas.getByText('failed')).toBeInTheDocument()

    // 2. Click on the completed specialist row to open in-drawer detail view
    const completedRow = canvas.getByRole('button', { name: /view details for forecast_load/i })
    await userEvent.click(completedRow)

    // 3. Verify in-drawer detail view contents
    const detailView = canvas.getByTestId('specialist-detail-view')
    await expect(detailView).toBeInTheDocument()
    await expect(canvas.getByText(/MAPE 6.4%/)).toBeInTheDocument()
    await expect(canvas.getByText('1.8k')).toBeInTheDocument()
    await expect(canvas.getByText('$0.03')).toBeInTheDocument()

    // 4. Click Back button to return to list view
    const backBtn = canvas.getByRole('button', { name: /back to specialists/i })
    await userEvent.click(backBtn)
    await expect(canvas.queryByTestId('specialist-detail-view')).not.toBeInTheDocument()
    await expect(canvas.getByText('forecast_load')).toBeInTheDocument()
  },
}

/** EMS tool renderer: dataset_inspect (table with columns, coverage, resolution, date range). */
export const ToolDatasetInspect: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView
        name="dataset_inspect"
        args={{ dataset: 'pv_bengtsfors_2025', rows: 35040, resolution: '15min' }}
        result={{
          content: [],
          isError: false,
          details: {
            outcome: 'ok',
            data: {
              dataset: 'pv_bengtsfors_2025',
              rows: 35040,
              resolution: '15min',
              date_range: ['2025-01-01', '2025-12-31'],
              columns: [
                {
                  name: 'power_kw',
                  type: 'float',
                  coverage: 0.998,
                  resolution: '15min',
                  date_range: ['2025-01-01', '2025-12-31'],
                },
                {
                  name: 'irradiance_wm2',
                  type: 'float',
                  coverage: 1.0,
                  resolution: '15min',
                },
                {
                  name: 'ambient_temp_c',
                  type: 'float',
                  coverage: 0.985,
                  resolution: '15min',
                },
              ],
            },
            duration_s: 0.12,
          },
        }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('pv_bengtsfors_2025 · 35,040 rows · 15min')).toBeInTheDocument()
    await expect(canvas.getByText('power_kw')).toBeInTheDocument()
    await expect(canvas.getAllByText('(float)')).toHaveLength(3)
    await expect(canvas.getByText('99.8%')).toBeInTheDocument()
    await expect(canvas.getByText('irradiance_wm2')).toBeInTheDocument()
    await expect(canvas.getByText('100.0%')).toBeInTheDocument()
    await expect(canvas.getByText('ambient_temp_c')).toBeInTheDocument()
    await expect(canvas.getByText('98.5%')).toBeInTheDocument()
  },
}

/** EMS tool renderer: get_explanation_artifact (AgentMarkdown + evidence list). */
export const ToolExplanationArtifact: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView
        name="get_explanation_artifact"
        args={{ artifact_id: 15 }}
        result={{
          content: [],
          isError: false,
          details: {
            outcome: 'ok',
            data: {
              title: 'Midday Peak Attribution',
              markdown: '### Overview\n\nSolar generation peaked at 13:15 UTC due to clear sky conditions and elevated GHI.',
              evidence: [
                {
                  block_id: 'shap_ghi',
                  title: 'Global horizontal irradiance',
                  method: 'shap',
                  importance: 0.58,
                  description: 'GHI sensor input was the primary positive contributor (+240 kW) to peak output.',
                },
                {
                  block_id: 'ig_temp',
                  title: 'Ambient temperature derating',
                  method: 'integrated_gradients',
                  importance: -0.12,
                  description: 'High cell temperature (38°C) reduced overall inverter conversion efficiency.',
                },
              ],
            },
            duration_s: 0.85,
          },
        }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('Midday Peak Attribution')).toBeInTheDocument()
    await expect(canvas.getByText('Overview')).toBeInTheDocument()
    await expect(canvas.getByText(/Solar generation peaked at 13:15 UTC/)).toBeInTheDocument()
    await expect(canvas.getByText('Evidence (2)')).toBeInTheDocument()
    await expect(canvas.getByText('Global horizontal irradiance')).toBeInTheDocument()
    await expect(canvas.getByText('shap')).toBeInTheDocument()
    await expect(canvas.getByText('imp: +0.58')).toBeInTheDocument()
    await expect(canvas.getByText('Ambient temperature derating')).toBeInTheDocument()
    await expect(canvas.getByText('integrated_gradients')).toBeInTheDocument()
  },
}

/** EMS tool renderer: get_evidence_block (single block view). */
export const ToolEvidenceBlock: Story = {
  decorators: [narrow],
  render: () => (
    <ToolCallList>
      <ToolView
        name="get_evidence_block"
        args={{ artifact_id: 15, block_id: 'shap_ghi' }}
        result={{
          content: [],
          isError: false,
          details: {
            outcome: 'ok',
            data: {
              title: 'Evidence: Global horizontal irradiance',
              markdown: 'Feature attribution confirms strong positive correlation with clear-sky index.',
              evidence: [
                {
                  block_id: 'shap_ghi',
                  title: 'GHI sensor attribution',
                  method: 'shap',
                  importance: 0.58,
                  units: 'kW',
                  description: 'Measured 840 W/m² at solar noon.',
                },
              ],
            },
            duration_s: 0.25,
          },
        }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('Evidence: Global horizontal irradiance')).toBeInTheDocument()
    await expect(canvas.getByText(/Feature attribution confirms strong positive correlation/)).toBeInTheDocument()
    await expect(canvas.getByText('GHI sensor attribution')).toBeInTheDocument()
    await expect(canvas.getByText('imp: +0.58 kW')).toBeInTheDocument()
  },
}
