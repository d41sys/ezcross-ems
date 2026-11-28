import { describe, expect, it, vi } from 'vitest'
import type { AgentFrame, AssistantMessage } from '@/lib/agent/frames'
import { AgentStore, INITIAL_SNAPSHOT, MAX_NOTICES } from '@/lib/agent/store'
import type { AgentPlan, AgentRun, InputCard } from '@/types/agent'

function manualScheduler() {
  const pending: (() => void)[] = []
  return {
    schedule: (cb: () => void) => {
      pending.push(cb)
      return () => {
        const i = pending.indexOf(cb)
        if (i >= 0) pending.splice(i, 1)
      }
    },
    flush: () => pending.splice(0).forEach(cb => cb()),
    pending,
  }
}

function setup() {
  const scheduler = manualScheduler()
  const store = new AgentStore({ schedule: scheduler.schedule, now: () => 1000 })
  const listener = vi.fn()
  store.subscribe(listener)
  return { store, scheduler, listener }
}

const assistant = (text: string, id = 'turn_1'): AssistantMessage => ({
  role: 'assistant',
  id,
  content: [{ type: 'text', text }],
  timestamp: 0,
})

const ev = (event: Extract<AgentFrame, { t: 'event' }>['event']): AgentFrame => ({ t: 'event', event })

const plan = { id: 7, version: 1, content_hash: 'h', state: 'proposed' } as AgentPlan
const run = { id: 3, plan_id: 7, status: 'running' } as AgentRun
const card: InputCard = { field: 'horizon', value: 24, status: 'confirmed' }

describe('AgentStore events', () => {
  it('agent_start / agent_end toggle working', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'agent_start' }))
    expect(store.getSnapshot().working).toBe(true)
    store.applyFrameForTest(ev({ type: 'agent_end' }))
    expect(store.getSnapshot().working).toBe(false)
  })

  it('message_start / message_update set the stream ghost', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'message_start', message: assistant('Hel') }))
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'Hel' }])
    store.applyFrameForTest(ev({ type: 'message_update', message: assistant('Hello') }))
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'Hello' }])
    expect(store.getSnapshot().streamDone).toBe(false)
  })

  it('message_end replaces the stream ghost with an entry', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'message_start', message: assistant('Hel') }))
    const final = { ...assistant('Hello world', 'msg_9'), stopReason: 'stop' as const }
    store.applyFrameForTest(ev({ type: 'message_end', message: final }))
    const s = store.getSnapshot()
    expect(s.stream).toBeNull()
    expect(s.streamDone).toBe(true)
    expect(s.entries).toEqual([{ type: 'message', id: 'msg_9', message: final }])
  })

  it('message_end upserts by id instead of duplicating', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'message_end', message: { role: 'user', id: 'msg_1', content: 'hi', timestamp: 0 } }))
    store.applyFrameForTest(ev({ type: 'message_end', message: assistant('first', 'msg_2') }))
    store.applyFrameForTest(ev({ type: 'message_end', message: assistant('second', 'msg_2') }))
    const s = store.getSnapshot()
    expect(s.entries.map(e => e.id)).toEqual(['msg_1', 'msg_2'])
    const last = s.entries[1]
    expect(last.type === 'message' && last.message.role === 'assistant' && last.message.content).toEqual([
      { type: 'text', text: 'second' },
    ])
  })

  it('message_end for user messages appends without touching the stream', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'message_start', message: assistant('a') }))
    store.applyFrameForTest(ev({ type: 'message_end', message: { role: 'user', content: 'hi', timestamp: 0 } }))
    const s = store.getSnapshot()
    expect(s.stream).not.toBeNull()
    expect(s.entries[0]).toMatchObject({ type: 'message', id: 'local_1' })
  })

  it('tool start / update / end lifecycle pairs by toolCallId', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'tool_execution_start', toolCallId: 'a', toolName: 'run_experiment', args: { x: 1 } }))
    store.applyFrameForTest(ev({ type: 'tool_execution_start', toolCallId: 'b', toolName: 'plan_diff', args: {} }))
    store.applyFrameForTest(
      ev({ type: 'tool_execution_update', toolCallId: 'a', toolName: 'run_experiment', args: { x: 1 }, partialResult: { pct: 50 } }),
    )
    let tools = store.getSnapshot().activeTools
    expect(tools.get('a')).toEqual({ toolCallId: 'a', toolName: 'run_experiment', args: { x: 1 }, intent: undefined, partialResult: { pct: 50 }, startedAt: 1000 })
    expect(tools.get('b')?.partialResult).toBeUndefined()
    store.applyFrameForTest(ev({ type: 'tool_execution_end', toolCallId: 'a', toolName: 'run_experiment', result: { outcome: 'ok' } }))
    tools = store.getSnapshot().activeTools
    expect([...tools.keys()]).toEqual(['b'])
  })

  it('tool update without a start creates the active tool', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'tool_execution_update', toolCallId: 'z', toolName: 't', args: {}, partialResult: 1 }))
    expect(store.getSnapshot().activeTools.get('z')?.partialResult).toBe(1)
  })

  it('notice appends and caps at MAX_NOTICES (newest last)', () => {
    const { store } = setup()
    for (let i = 0; i < MAX_NOTICES + 5; i++) store.applyFrameForTest(ev({ type: 'notice', level: 'info', message: `n${i}` }))
    const notices = store.getSnapshot().notices
    expect(notices).toHaveLength(MAX_NOTICES)
    expect(notices[0].message).toBe('n5')
    expect(notices.at(-1)?.message).toBe(`n${MAX_NOTICES + 4}`)
  })
})

describe('AgentStore ems frames', () => {
  it('cards / plan / questions / run', () => {
    const { store } = setup()
    store.applyFrameForTest({ t: 'ems', kind: 'cards', cards: [card] })
    store.applyFrameForTest({ t: 'ems', kind: 'plan', plan })
    store.applyFrameForTest({ t: 'ems', kind: 'questions', questions: ['Why?'] })
    store.applyFrameForTest({ t: 'ems', kind: 'run', run })
    const s = store.getSnapshot()
    expect(s.cards).toEqual([card])
    expect(s.plan).toBe(plan)
    expect(s.questions).toEqual(['Why?'])
    expect(s.run).toBe(run)
    store.applyFrameForTest({ t: 'ems', kind: 'questions', questions: null })
    expect(store.getSnapshot().questions).toBeNull()
  })

  it('specialist upserts by task_name into an omp-like snapshot list', () => {
    const { store } = setup()
    store.applyFrameForTest({
      t: 'ems',
      kind: 'specialist',
      task_name: 'forecast',
      status: 'running',
      started_at: '2026-10-09T10:00:00Z',
    })
    store.applyFrameForTest({
      t: 'ems',
      kind: 'specialist',
      task_name: 'forecast',
      status: 'completed',
      summary: 'done',
      finished_at: '2026-10-09T10:00:30Z',
      usage: { tokens: 1200, cost: 0.04, durationMs: 30000 },
    })
    expect(store.getSnapshot().specialists).toEqual([
      {
        id: 'forecast',
        taskName: 'forecast',
        status: 'completed',
        startedAt: '2026-10-09T10:00:00Z',
        finishedAt: '2026-10-09T10:00:30Z',
        summary: 'done',
        usage: { tokens: 1200, cost: 0.04, durationMs: 30000 },
      },
    ])
  })

  it('reasoning_summary is keyed by messageId', () => {
    const { store } = setup()
    store.applyFrameForTest({ t: 'ems', kind: 'reasoning_summary', messageId: 'msg_2', summary: 'why', duration_s: 3 })
    expect(store.getSnapshot().reasoningSummaries.get('msg_2')).toEqual({ summary: 'why', durationS: 3 })
  })
})

describe('AgentStore snapshot frame', () => {
  it('replaces entries, working, tools and clears the ghost', () => {
    const { store } = setup()
    store.applyFrameForTest(ev({ type: 'message_start', message: assistant('x') }))
    store.applyFrameForTest({
      t: 'snapshot',
      conversation: null,
      entries: [{ type: 'message', id: 'msg_1', message: { role: 'user', content: 'hi', timestamp: 0 } }],
      working: true,
      activeTools: [{ toolCallId: 'a', toolName: 't', args: {}, startedAt: 5 }],
    })
    const s = store.getSnapshot()
    expect(s.stream).toBeNull()
    expect(s.entries).toHaveLength(1)
    expect(s.working).toBe(true)
    expect(s.activeTools.get('a')?.startedAt).toBe(5)
  })
})

describe('AgentStore commits', () => {
  it('coalesces N message_updates into one commit per frame', () => {
    const { store, scheduler, listener } = setup()
    for (let i = 1; i <= 10; i++) store.apply(ev({ type: 'message_update', message: assistant('x'.repeat(i)) }))
    expect(listener).not.toHaveBeenCalled()
    expect(store.getSnapshot()).toBe(INITIAL_SNAPSHOT)
    expect(scheduler.pending).toHaveLength(1)
    scheduler.flush()
    expect(listener).toHaveBeenCalledTimes(1)
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'x'.repeat(10) }])
  })

  it('coalesces tool_execution_update too', () => {
    const { store, scheduler, listener } = setup()
    for (let i = 0; i < 5; i++) store.apply(ev({ type: 'tool_execution_update', toolCallId: 'a', toolName: 't', args: {}, partialResult: i }))
    expect(listener).not.toHaveBeenCalled()
    scheduler.flush()
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('a non-coalescable frame flushes pending updates synchronously', () => {
    const { store, scheduler, listener } = setup()
    store.apply(ev({ type: 'message_update', message: assistant('a') }))
    store.apply(ev({ type: 'message_end', message: assistant('ab', 'msg_1') }))
    expect(listener).toHaveBeenCalledTimes(1)
    expect(scheduler.pending).toHaveLength(0)
    expect(store.getSnapshot().entries).toHaveLength(1)
  })

  it('ignores unknown frames and event types without committing', () => {
    const { store, listener } = setup()
    store.applyFrameForTest({ t: 'bogus' } as unknown as AgentFrame)
    store.applyFrameForTest(ev({ type: 'turn_start' } as unknown as Parameters<typeof ev>[0]))
    store.applyFrameForTest({ t: 'ems', kind: 'bogus' } as unknown as AgentFrame)
    expect(listener).not.toHaveBeenCalled()
    expect(store.getSnapshot()).toBe(INITIAL_SNAPSHOT)
  })

  it('keeps snapshot identity when nothing changes', () => {
    const { store, listener } = setup()
    store.applyFrameForTest(ev({ type: 'agent_end' }))
    store.applyFrameForTest(ev({ type: 'tool_execution_end', toolCallId: 'missing', toolName: 't', result: null }))
    store.setPhase('idle')
    expect(store.getSnapshot()).toBe(INITIAL_SNAPSHOT)
    expect(listener).not.toHaveBeenCalled()
  })

  it('new snapshot reference per commit; untouched collections keep identity', () => {
    const { store } = setup()
    store.applyFrameForTest({ t: 'ems', kind: 'cards', cards: [card] })
    const before = store.getSnapshot()
    store.applyFrameForTest(ev({ type: 'agent_start' }))
    const after = store.getSnapshot()
    expect(after).not.toBe(before)
    expect(after.cards).toBe(before.cards)
    expect(after.entries).toBe(before.entries)
  })

  it('unsubscribe stops notifications; dispose cancels a pending commit', () => {
    const { store, scheduler } = setup()
    const l = vi.fn()
    const off = store.subscribe(l)
    off()
    store.applyFrameForTest(ev({ type: 'agent_start' }))
    expect(l).not.toHaveBeenCalled()
    store.apply(ev({ type: 'message_update', message: assistant('a') }))
    store.dispose()
    expect(scheduler.pending).toHaveLength(0)
  })

  it('setPhase / setQueuedCount / reset', () => {
    const { store } = setup()
    store.setPhase('live')
    store.setQueuedCount(2)
    store.applyFrameForTest(ev({ type: 'agent_start' }))
    expect(store.getSnapshot()).toMatchObject({ phase: 'live', queuedCount: 2, working: true })
    store.reset()
    expect(store.getSnapshot()).toMatchObject({ phase: 'live', queuedCount: 0, working: false })
  })
})
