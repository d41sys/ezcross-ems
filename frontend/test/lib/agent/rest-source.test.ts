import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { restSource, agentMessageToWire } from '@/lib/agent/rest-source'
import { AgentStore } from '@/lib/agent/store'
import type { AgentFrame } from '@/lib/agent/frames'
import type { AgentMessage } from '@/types/agent'

function conv(id: number, state: string) {
  return {
    id,
    workspace_id: 1,
    owner_id: 1,
    title: 'Loaded',
    state,
    created_at: '2026-09-22T08:00:00Z',
    updated_at: '2026-09-22T08:00:00Z',
  }
}

vi.mock('@/lib/api/agent', () => ({
  createConversation: vi.fn(async () => ({
    id: 7,
    workspace_id: 1,
    owner_id: 1,
    title: 'New',
    state: 'collecting',
    created_at: '2026-09-22T08:00:00Z',
    updated_at: '2026-09-22T08:00:00Z',
  })),
  sendMessage: vi.fn(async () => ({
    messages: [
      {
        id: 11,
        conversation_id: 7,
        role: 'assistant',
        message_type: 'text',
        content: 'On it.',
        entity_refs: [],
        citations: [],
        created_at: '2026-09-22T08:01:00Z',
      },
    ],
    cards: [{ field: 'service', value: 'optimisation', status: 'confirmed' }],
    questions: ['Horizon?'],
    plan: null,
  })),
  getConversation: vi.fn(async (id: number) => conv(id, 'planning')),
  getConversationHistory: vi.fn(async () => ({
    messages: [
      {
        id: 1,
        conversation_id: 9,
        role: 'user',
        message_type: 'text',
        content: 'Hi',
        entity_refs: [],
        citations: [],
        created_at: '2026-09-22T08:00:00Z',
      },
    ],
    cards: [],
    plan: null,
    run: {
      id: 5,
      plan_id: 2,
      status: 'completed',
      idempotency_key: 'k5',
      created_at: '2026-09-22T08:01:00Z',
    },
  })),
  approvePlan: vi.fn(async () => ({
    plan: {
      id: 3,
      conversation_id: 7,
      version: 1,
      content_hash: 'abc',
      payload: {},
      state: 'approved',
      approved_by: 1,
      approved_at: '2026-09-22T08:02:00Z',
      created_at: '2026-09-22T08:01:00Z',
    },
    run: {
      id: 42,
      plan_id: 3,
      status: 'queued',
      idempotency_key: 'k',
      created_at: '2026-09-22T08:02:00Z',
    },
    conversation: conv(7, 'running'),
  })),
  cancelRun: vi.fn(async () => ({
    run: {
      id: 42,
      plan_id: 3,
      status: 'running',
      idempotency_key: 'k',
      cancellation_requested_at: '2026-09-22T08:03:00Z',
      finished_at: null,
      created_at: '2026-09-22T08:02:00Z',
    },
    conversation: conv(7, 'running'),
  })),
}))

import { approvePlan, cancelRun, createConversation, getConversationHistory, sendMessage } from '@/lib/api/agent'

function setup(initialId: number | null = null) {
  let conversationId: number | null = initialId
  const store = new AgentStore()
  const frames: AgentFrame[] = []
  const source = restSource({
    getToken: () => 'token',
    getConversationId: () => conversationId,
    setConversationId: id => {
      conversationId = id
    },
  })
  const disconnect = source.connect(null, frame => {
    frames.push(frame)
    store.applyFrameForTest(frame)
  })
  return { source, store, frames, disconnect, getId: () => conversationId }
}

describe('agentMessageToWire', () => {
  it('uses msg_<id> and maps error turns to stopReason error', () => {
    const user = agentMessageToWire({
      id: 4,
      conversation_id: 1,
      role: 'user',
      message_type: 'text',
      content: 'hello',
      entity_refs: [],
      citations: [],
      created_at: '2026-09-22T08:00:00Z',
    } satisfies AgentMessage)
    expect(user).toMatchObject({ role: 'user', id: 'msg_4', content: 'hello' })

    const err = agentMessageToWire({
      id: 5,
      conversation_id: 1,
      role: 'assistant',
      message_type: 'error',
      content: 'boom',
      entity_refs: [],
      citations: [],
      created_at: '2026-09-22T08:00:00Z',
    })
    expect(err).toMatchObject({ role: 'assistant', id: 'msg_5', stopReason: 'error' })
  })
})

describe('restSource', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('exposes abort/stream false and rejects abort', async () => {
    const { source, disconnect } = setup()
    expect(source.capabilities).toEqual({ abort: false, stream: false })
    await expect(source.abort()).rejects.toThrow(/not supported/i)
    disconnect()
  })

  it('cancelRun posts the cancel and emits the returned run', async () => {
    const { source, store, disconnect } = setup(7)
    await source.cancelRun(42)
    expect(cancelRun).toHaveBeenCalledWith(7, 42, 'token')
    expect(store.getSnapshot().run).toMatchObject({ id: 42, status: 'running' })
    expect(store.getSnapshot().run?.cancellation_requested_at).toBe('2026-09-22T08:03:00Z')
    disconnect()
  })

  it('cancelRun failures become an error notice', async () => {
    vi.mocked(cancelRun).mockRejectedValueOnce(new Error('down'))
    const { source, store, disconnect } = setup(7)
    await source.cancelRun(42)
    expect(store.getSnapshot().notices.some(n => n.level === 'error')).toBe(true)
    disconnect()
  })

  it('cancelRun updates the conversation state from the server', async () => {
    vi.mocked(cancelRun).mockResolvedValueOnce({
      run: { id: 42, plan_id: 3, status: 'cancelled', idempotency_key: 'k', created_at: '2026-09-22T08:02:00Z' },
      conversation: { ...conv(7, 'cancelled'), state: 'cancelled' },
    })
    const { source, store, disconnect } = setup(7)
    await source.cancelRun(42)
    expect(store.getSnapshot().run?.status).toBe('cancelled')
    expect(store.getSnapshot().conversation).toMatchObject({ id: 7, state: 'cancelled' })
    disconnect()
  })

  it('ignores a conversation update for a conversation the user already left', async () => {
    vi.mocked(cancelRun).mockResolvedValueOnce({
      run: { id: 42, plan_id: 3, status: 'cancelled', idempotency_key: 'k', created_at: '2026-09-22T08:02:00Z' },
      conversation: { ...conv(7, 'cancelled'), state: 'cancelled' },
    })
    const { source, store, disconnect } = setup(7)
    store.applyFrameForTest({ t: 'ems', kind: 'conversation', conversation: { ...conv(8, 'running'), state: 'running' } })
    await source.cancelRun(42)
    expect(store.getSnapshot().conversation).toMatchObject({ id: 8, state: 'running' })
    disconnect()
  })

  it('prompt creates a conversation, emits agent_start/user/assistant/ems/agent_end', async () => {
    const { source, store, disconnect } = setup()
    await source.prompt('Plan a study')
    expect(createConversation).toHaveBeenCalledTimes(1)
    expect(sendMessage).toHaveBeenCalledWith(7, 'Plan a study', 'token')
    const snap = store.getSnapshot()
    expect(snap.working).toBe(false)
    expect(snap.conversation?.id).toBe(7)
    expect(snap.entries.map(e => (e.type === 'message' ? e.message.role : e.type))).toEqual(['user', 'assistant'])
    expect(snap.cards).toEqual([{ field: 'service', value: 'optimisation', status: 'confirmed' }])
    expect(snap.questions).toEqual(['Horizon?'])
    disconnect()
  })

  it('does not re-emit assistant replies the endpoint returns again on later turns', async () => {
    const { source, store, disconnect } = setup()
    await source.prompt('Plan a study')
    const first = await vi.mocked(sendMessage).getMockImplementation()!(7, '', '')
    vi.mocked(sendMessage).mockResolvedValueOnce({
      ...first,
      messages: [
        ...first.messages,
        { ...first.messages[0], id: 12, content: 'Which algorithms?', created_at: '2026-09-22T08:03:00Z' },
      ],
    })
    await source.prompt('optimisation')
    const ids = store.getSnapshot().entries.map(e => e.id)
    expect(new Set(ids).size, ids.join(',')).toBe(ids.length)
    expect(ids.filter(id => id.startsWith('msg_'))).toEqual(['msg_11', 'msg_12'])
    disconnect()
  })

  it('prompt errors become a notice and an error assistant turn', async () => {
    vi.mocked(sendMessage).mockRejectedValueOnce(new Error('down'))
    const { source, store, disconnect } = setup(7)
    await source.prompt('Retry')
    const snap = store.getSnapshot()
    expect(snap.notices.some(n => n.level === 'error')).toBe(true)
    const last = snap.entries.at(-1)
    expect(last?.type).toBe('message')
    if (last?.type === 'message' && last.message.role === 'assistant') {
      expect(last.message.stopReason).toBe('error')
    }
    disconnect()
  })

  it('approvePlan emits plan and run frames', async () => {
    const { source, store, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    expect(approvePlan).toHaveBeenCalled()
    expect(store.getSnapshot().plan?.state).toBe('approved')
    expect(store.getSnapshot().run?.id).toBe(42)
    expect(store.getSnapshot().conversation).toMatchObject({ id: 7, state: 'running' })
    disconnect()
  })

  it('connect(id) loads history into the store', async () => {
    let conversationId: number | null = null
    const store = new AgentStore()
    const source = restSource({
      getToken: () => 'token',
      getConversationId: () => conversationId,
      setConversationId: id => {
        conversationId = id
      },
    })
    source.connect(9, f => store.applyFrameForTest(f))
    await vi.waitFor(() => expect(store.getSnapshot().conversation?.id).toBe(9))
    expect(store.getSnapshot().entries).toHaveLength(1)
    expect(conversationId).toBe(9)
    await vi.waitFor(() => expect(store.getSnapshot().run).toMatchObject({ id: 5, status: 'completed' }))
  })
})

describe('restSource run polling (F7)', () => {
  const run = (status: string) => ({
    id: 42,
    plan_id: 3,
    status,
    idempotency_key: 'k',
    created_at: '2026-09-22T08:02:00Z',
  })
  const history = (status: string, messages: AgentMessage[] = []) => ({
    messages,
    cards: [],
    plan: null,
    run: run(status) as never,
  })
  const reply: AgentMessage = {
    id: 30,
    conversation_id: 7,
    role: 'assistant',
    message_type: 'text',
    content: 'Run finished.',
    entity_refs: [],
    citations: [],
    created_at: '2026-09-22T08:05:00Z',
  }
  let hidden = false

  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers()
    hidden = false
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
    vi.mocked(getConversationHistory).mockResolvedValue(history('running'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.mocked(getConversationHistory).mockReset()
  })

  it('does not poll while idle', async () => {
    const { disconnect } = setup(7)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(getConversationHistory).not.toHaveBeenCalled()
    disconnect()
  })

  it('starts after approve and stops on a completed run, landing new messages once', async () => {
    const { source, store, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    expect(getConversationHistory).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(getConversationHistory).toHaveBeenCalledTimes(1)
    expect(store.getSnapshot().run?.status).toBe('running')

    vi.mocked(getConversationHistory).mockResolvedValue(history('completed', [reply]))
    await vi.advanceTimersByTimeAsync(2_000)
    expect(store.getSnapshot().run?.status).toBe('completed')
    expect(store.getSnapshot().entries.filter(e => e.id === 'msg_30')).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(30_000)
    expect(getConversationHistory).toHaveBeenCalledTimes(2)
    disconnect()
  })

  it('stops on a cancelled run', async () => {
    const { source, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    vi.mocked(getConversationHistory).mockResolvedValue(history('cancelled'))
    await vi.advanceTimersByTimeAsync(2_000)
    await vi.advanceTimersByTimeAsync(20_000)
    expect(getConversationHistory).toHaveBeenCalledTimes(1)
    disconnect()
  })

  it('backs off to 10 s after a minute', async () => {
    const { source, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    await vi.advanceTimersByTimeAsync(60_000)
    const calls = vi.mocked(getConversationHistory).mock.calls.length
    expect(calls).toBe(30)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(getConversationHistory).toHaveBeenCalledTimes(calls + 1)
    disconnect()
  })

  it('pauses while the tab is hidden and resumes on visibilitychange', async () => {
    const { source, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    hidden = true
    await vi.advanceTimersByTimeAsync(2_000)
    expect(getConversationHistory).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(20_000)
    expect(getConversationHistory).toHaveBeenCalledTimes(1)
    hidden = false
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(0)
    expect(getConversationHistory).toHaveBeenCalledTimes(2)
    disconnect()
  })

  it('stops on disconnect', async () => {
    const { source, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    disconnect()
    await vi.advanceTimersByTimeAsync(20_000)
    expect(getConversationHistory).not.toHaveBeenCalled()
  })

  it('stops on conversation switch', async () => {
    const { source, disconnect } = setup(7)
    await source.approvePlan({ id: 3, version: 1, content_hash: 'abc' })
    vi.mocked(getConversationHistory).mockResolvedValue(history('completed'))
    source.connect(9, () => {})
    await vi.advanceTimersByTimeAsync(20_000)
    // Only the history load for conversation 9; no poll for 7.
    expect(vi.mocked(getConversationHistory).mock.calls.map(c => c[0])).toEqual([9])
    disconnect()
  })
})
