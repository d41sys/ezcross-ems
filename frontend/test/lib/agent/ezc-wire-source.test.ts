import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/api/core'
import {
  WIRE_MAX_RECONNECTS,
  WIRE_READY_TIMEOUT_MS,
  ezcWireSource,
  isEzcWireSourceEnabled,
  type WireSocket,
} from '@/lib/agent/ezc-wire-source'
import { parseHostFrame } from '@/lib/agent/ezc-wire-types'
import type { AssistantMessage } from '@/lib/agent/frames'
import { AgentStore } from '@/lib/agent/store'

// Vitest runs from `frontend/`; the fixtures are written by the harness (`ezc-wire` host-fixtures test).
const FIXTURES = resolve(process.cwd(), '../harness/packages/ezc-wire/test/fixtures')
const ndjson = (name: string): string[] => readFileSync(`${FIXTURES}/${name}`, 'utf8').trimEnd().split('\n')

class FakeSocket {
  readyState = 1
  sent: string[] = []
  closed = false
  #listeners = new Map<string, ((event: { data?: unknown }) => void)[]>()

  addEventListener(type: string, fn: (event: { data?: unknown }) => void) {
    this.#listeners.set(type, [...(this.#listeners.get(type) ?? []), fn])
  }
  removeEventListener() {}
  send(data: string) {
    this.sent.push(data)
  }
  close() {
    this.closed = true
    this.readyState = 3
  }
  /** Delivers a host frame (object or raw text) to the source. */
  receive(frame: unknown) {
    const data = typeof frame === 'string' ? frame : JSON.stringify(frame)
    for (const fn of this.#listeners.get('message') ?? []) fn({ data })
  }
  /** Server-side close. */
  drop() {
    this.readyState = 3
    for (const fn of this.#listeners.get('close') ?? []) fn({})
  }
  sentFrames(): Record<string, unknown>[] {
    return this.sent.map(s => JSON.parse(s) as Record<string, unknown>)
  }
}

const welcome = () => ({
  t: 'welcome',
  proto: 2,
  state: { isStreaming: false, queuedMessageCount: 0 },
})
const snapshot = (over: Record<string, unknown> = {}) => ({
  t: 'snapshot',
  sessionId: 's1',
  isStreaming: false,
  messages: [],
  activeTools: [],
  ...over,
})
/** What the host sends on every hello, in one tick. */
const handshake = (socket: FakeSocket, over: Record<string, unknown> = {}) => {
  socket.receive(welcome())
  socket.receive(snapshot(over))
}
const ev = (event: Record<string, unknown>) => ({ t: 'event', event })
const assistant = (text: string, stopReason = 'stop', timestamp = 1000) => ({
  role: 'assistant',
  content: [{ type: 'text', text }],
  model: 'scripted-1',
  stopReason,
  timestamp,
})

function rig(getToken: () => string | null = () => 'jwt', prepare?: (openSocket: ReturnType<typeof vi.fn>) => void) {
  const store = new AgentStore({
    schedule: cb => {
      cb()
      return () => {}
    },
  })
  const sockets: FakeSocket[] = []
  const openSocket = vi.fn(async () => {
    const socket = new FakeSocket()
    sockets.push(socket)
    return socket as unknown as WireSocket
  })
  prepare?.(openSocket)
  const source = ezcWireSource({ getToken, openSocket })
  const disconnect = source.connect(null, frame => store.applyFrameForTest(frame))
  return { store, sockets, openSocket, source, disconnect }
}

/** Connects and completes the handshake. */
async function ready(isStreaming = false) {
  const r = rig()
  await vi.advanceTimersByTimeAsync(0)
  handshake(r.sockets[0]!, { isStreaming })
  return { ...r, socket: r.sockets[0]! }
}

const lastAssistant = (store: AgentStore) => {
  const entries = store.getSnapshot().entries
  const messages = entries.flatMap(e => (e.type === 'message' && e.message.role === 'assistant' ? [e.message] : []))
  return messages[messages.length - 1] as AssistantMessage | undefined
}

beforeEach(() => {
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
})

describe('ezc-wire fixture parity', () => {
  it('replays a full recorded turn into the store without duplicates or leaked thinking', async () => {
    const { store, socket } = await ready()
    const lines = ndjson('host-frames.ndjson')
    for (const line of lines) expect(parseHostFrame(line), line).not.toBeNull()
    // The closing error + bye pair is covered by the protocol-mismatch test.
    for (const line of lines.slice(0, -2)) socket.receive(line)
    const snap = store.getSnapshot()
    expect(snap.entries.map(e => (e.type === 'message' ? e.message.role : e.type))).toEqual([
      'user',
      'assistant',
      'toolResult',
      'assistant',
    ])
    const ids = snap.entries.map(e => e.id)
    expect(ids).toEqual(['user-7:0', 'user-7:1', 'user-7:2', 'user-7:3'])
    // The assistant row that carried the tool call dropped its thinking block and keeps the call.
    const withCall = snap.entries[1]!
    expect(withCall.type === 'message' && withCall.message.role === 'assistant' && withCall.message.content.map(b => b.type)).toEqual([
      'text',
      'toolCall',
    ])
    const result = snap.entries[2]!
    expect(result.type === 'message' && result.message.role === 'toolResult' && result.message.details).toEqual({
      outcome: 'ok',
      data: { rows: 8760 },
    })
    expect(lastAssistant(store)?.stopReason).toBe('aborted')
    expect(snap.working).toBe(false)
    expect(snap.stream).toBeNull()
    // Tool call 1 was gated, then ran: no approval question is left behind.
    expect(snap.questions).toBeNull()
  })

  it('sends client frames equal to the ezc-wire encoder output', async () => {
    const { source, socket } = await ready()
    await source.prompt('Forecast Innova')
    await source.steer('Use the weekday profile')
    await source.followUp('Then compare with the baseline')
    await source.approve('call-1')
    await source.deny('call-2', 'Not on the production dataset')
    // The host's own question frame (fixture) and a second one with no matching option: `selected` vs `custom`.
    socket.receive(ndjson('host-frames.ndjson').find(line => line.includes('"question-request"'))!)
    socket.receive({ t: 'question-request', id: 'call-q2', question: 'Which model?', options: [{ label: 'TiDE' }] })
    await source.answer([{ question: 'Accept these pre-flight issues?', answer: 'Accept' }])
    await source.answer([{ question: 'Which model?', answer: 'Use the model from last week' }])
    await source.abort()
    void source.newConversation()
    await vi.advanceTimersByTimeAsync(0)
    await source.signInToModel?.()
    await source.setModel?.('gpt-6-sol')
    await source.setModel?.('gpt-6-sol', 'high')
    expect(socket.sentFrames()).toEqual(ndjson('client-frames.ndjson').map(line => JSON.parse(line)))
  })

  it('skips unknown frame tags, malformed payloads and bad JSON without losing later frames', async () => {
    const { store, socket } = await ready()
    socket.receive('not json')
    socket.receive({ t: 'telepathy', mood: 'good' })
    socket.receive(ev({ type: 'message_end', message: { role: 'assistant', content: 'oops', timestamp: 1 } }))
    socket.receive(ev({ type: 'message_end', message: assistant('still here') }))
    expect(lastAssistant(store)?.content).toEqual([{ type: 'text', text: 'still here' }])
    expect(store.getSnapshot().entries).toHaveLength(1)
  })

  it('skips one unreadable snapshot message and keeps the rest of the transcript', async () => {
    const { store, socket } = await ready()
    socket.receive(
      snapshot({
        messages: [{ role: 'user', content: 'kept', timestamp: 1, id: 's1:0' }, { role: 'user', content: 'no timestamp' }, assistant('also kept')],
      }),
    )
    expect(store.getSnapshot().entries).toHaveLength(2)
  })
})

describe('context usage', () => {
  const state = (contextUsage?: unknown) => ({ t: 'state', state: { isStreaming: false, queuedMessageCount: 0, contextUsage } })

  it('follows what the host reports, and drops a count it cannot use', async () => {
    const { store, socket } = await ready()
    const usage = () => store.getSnapshot().contextUsage
    expect(usage()).toBeNull()
    socket.receive(state({ tokens: 48_200, contextWindow: 272_000, percent: 17.7 }))
    expect(usage()).toEqual({ tokens: 48_200, contextWindow: 272_000 })
    socket.receive(state({ tokens: 48_200, contextWindow: 0, percent: null }))
    expect(usage()).toBeNull()
    socket.receive(state({ tokens: 60_000, contextWindow: 272_000, percent: 22 }))
    socket.receive(state())
    expect(usage()).toBeNull()
  })
})

describe('reload replay (host-replay.ndjson)', () => {
  const replay = ndjson('host-replay.ndjson')
  const [welcomeLine, midTool, approvalLine, midStream, finalReply, afterNew] = replay as [string, string, string, string, string, string]
  const rolesOf = (store: AgentStore) => store.getSnapshot().entries.map(e => (e.type === 'message' ? e.message.role : e.type))

  it('reload while a tool waits for approval: transcript, running tool and one card, thinking stripped', async () => {
    const { store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    for (const line of replay) expect(parseHostFrame(line), line).not.toBeNull()
    sockets[0]!.receive(welcomeLine)
    sockets[0]!.receive(midTool)
    sockets[0]!.receive(approvalLine)
    const snap = store.getSnapshot()
    expect(snap.entries.map(e => e.id)).toEqual(['user-7:0', 'user-7:1'])
    expect(rolesOf(store)).toEqual(['user', 'assistant'])
    expect(JSON.stringify(snap.entries)).not.toContain('plan the run')
    expect(snap.working).toBe(true)
    expect([...snap.activeTools.keys()]).toEqual(['call-1'])
    expect(snap.questions).toHaveLength(1)

    // The same approval delivered again (another attach) is still one card.
    sockets[0]!.receive(approvalLine)
    expect(store.getSnapshot().questions).toHaveLength(1)
  })

  it('reload while the reply streams: partial text restored, the final message lands once under the same id', async () => {
    const { store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    sockets[0]!.receive(welcomeLine)
    sockets[0]!.receive(midStream)
    let snap = store.getSnapshot()
    expect(snap.entries.map(e => e.id)).toEqual(['user-7:0', 'user-7:1', 'user-7:2'])
    expect(snap.stream).toMatchObject({ id: 'user-7:3', content: [{ type: 'text', text: '8760 hourly rows, no gaps' }] })
    expect(snap.working).toBe(true)
    expect(snap.activeTools.size).toBe(0)
    expect(snap.questions).toBeNull()

    sockets[0]!.receive(finalReply)
    snap = store.getSnapshot()
    expect(snap.entries.map(e => e.id)).toEqual(['user-7:0', 'user-7:1', 'user-7:2', 'user-7:3'])
    expect(snap.stream).toBeNull()
  })

  it('a snapshot clears the cards of the previous attach before the host re-sends the open ones', async () => {
    const { store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    sockets[0]!.receive(welcomeLine)
    sockets[0]!.receive(midTool)
    sockets[0]!.receive(approvalLine)
    sockets[0]!.receive(midStream)
    expect(store.getSnapshot().questions).toBeNull()
  })

  it('an empty snapshot of a new session empties the transcript', async () => {
    const { store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    sockets[0]!.receive(welcomeLine)
    sockets[0]!.receive(midStream)
    sockets[0]!.receive(afterNew)
    expect(rolesOf(store)).toEqual([])
    expect(store.getSnapshot()).toMatchObject({ stream: null, working: false })
  })
})

describe('approvals across tabs and reconnects', () => {
  const request = { t: 'approval-request', id: 'call-9', toolCallId: 'call-9', toolName: 'run_experiment', args: { model: 'lgbm' }, level: 'dispatch' }

  it('after a reconnect the re-sent approval is one card and approving it sends the host id', async () => {
    const { source, store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    handshake(sockets[0]!, { isStreaming: true })
    sockets[0]!.receive(request)
    sockets[0]!.drop()
    expect(store.getSnapshot().questions).toBeNull()
    await vi.advanceTimersByTimeAsync(1_000)
    handshake(sockets[1]!, { isStreaming: true })
    sockets[1]!.receive(request)
    expect(store.getSnapshot().questions).toHaveLength(1)
    await source.answer([{ question: store.getSnapshot().questions![0]!, answer: 'yes' }])
    expect(sockets[1]!.sentFrames().at(-1)).toEqual({ t: 'approve', id: 'call-9' })
    expect(store.getSnapshot().questions).toBeNull()
  })

  it('approval-end from the host settles the card (answered in another tab) and keeps the run busy', async () => {
    const { store, socket } = await ready(true)
    socket.receive(request)
    expect(store.getSnapshot().questions).toHaveLength(1)
    socket.receive({ t: 'approval-end', id: 'call-9', approved: true })
    expect(store.getSnapshot().questions).toBeNull()
    expect(store.getSnapshot().working).toBe(true)
  })
})

describe('new conversation', () => {
  it('sends new_session, resolves once the empty snapshot arrives, and the transcript is gone', async () => {
    const { source, store, socket } = await ready()
    socket.receive(snapshot({ messages: [{ role: 'user', content: 'old', timestamp: 1, id: 's1:0' }, { ...assistant('old answer'), id: 's1:1' }] }))
    expect(store.getSnapshot().entries).toHaveLength(2)
    let started: boolean | undefined
    void source.newConversation().then(v => (started = v))
    await vi.advanceTimersByTimeAsync(0)
    expect(socket.sentFrames().at(-1)).toEqual({ t: 'new_session' })
    expect(started).toBeUndefined()
    socket.receive(snapshot({ sessionId: 's2' }))
    await vi.advanceTimersByTimeAsync(0)
    expect(started).toBe(true)
    expect(store.getSnapshot().entries).toHaveLength(0)
  })

  it('when the host is busy it resolves false, shows its message and keeps the transcript', async () => {
    const { source, store, socket } = await ready()
    socket.receive(snapshot({ messages: [{ role: 'user', content: 'old', timestamp: 1, id: 's1:0' }] }))
    let started: boolean | undefined
    void source.newConversation().then(v => (started = v))
    await vi.advanceTimersByTimeAsync(0)
    socket.receive({ t: 'error', code: 'session_busy', message: 'A run is active' })
    await vi.advanceTimersByTimeAsync(0)
    expect(started).toBe(false)
    expect(store.getSnapshot().entries).toHaveLength(1)
    expect(store.getSnapshot().notices.at(-1)).toMatchObject({ level: 'error', message: 'A run is active' })
  })

  it('resolves false when the connection drops before the host answers', async () => {
    const { source, socket } = await ready()
    let started: boolean | undefined
    void source.newConversation().then(v => (started = v))
    await vi.advanceTimersByTimeAsync(0)
    socket.drop()
    await vi.advanceTimersByTimeAsync(0)
    expect(started).toBe(false)
  })
})

describe('streaming and stop', () => {
  it('grows the streaming ghost from full partial messages and lands it as one entry', async () => {
    const { store, socket } = await ready()
    socket.receive(ev({ type: 'agent_start' }))
    socket.receive(ev({ type: 'message_start', message: assistant('') }))
    socket.receive(ev({ type: 'message_update', message: assistant('Fore') }))
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'Fore' }])
    socket.receive(ev({ type: 'message_update', message: assistant('Forecast ready') }))
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'Forecast ready' }])
    expect(store.getSnapshot().entries).toHaveLength(0)
    socket.receive(ev({ type: 'message_end', message: assistant('Forecast ready') }))
    const snap = store.getSnapshot()
    expect(snap.stream).toBeNull()
    expect(snap.entries).toHaveLength(1)
  })

  it('never shows raw model thinking, in the streaming ghost or the landed entry', async () => {
    const { store, socket } = await ready()
    const withThinking = (text: string) => ({
      ...assistant(text),
      content: [{ type: 'thinking', thinking: 'secret chain of thought' }, { type: 'text', text }],
    })
    socket.receive(ev({ type: 'message_update', message: withThinking('Answer') }))
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'Answer' }])
    socket.receive(ev({ type: 'message_end', message: withThinking('Answer') }))
    expect(JSON.stringify(store.getSnapshot().entries)).not.toContain('secret chain of thought')
  })

  it('Stop sends abort and the turn ends aborted with the drawer idle again', async () => {
    const { source, store, socket } = await ready()
    await source.prompt('long job')
    expect(store.getSnapshot().working).toBe(true)
    socket.receive(ev({ type: 'message_start', message: assistant('Working') }))
    await source.abort()
    expect(socket.sentFrames().at(-1)).toEqual({ t: 'abort' })
    socket.receive(ev({ type: 'message_end', message: { ...assistant('Working', 'aborted'), errorMessage: 'Request was aborted' } }))
    socket.receive(ev({ type: 'agent_end' }))
    expect(lastAssistant(store)?.stopReason).toBe('aborted')
    expect(store.getSnapshot().working).toBe(false)
  })

  it('reports a Stop that cannot be delivered instead of throwing', async () => {
    const { source, store, socket } = await ready()
    socket.readyState = 3
    await expect(source.abort()).resolves.toBeUndefined()
    expect(store.getSnapshot().notices.at(-1)).toMatchObject({ level: 'error' })
  })

  it('surfaces a failed prompt as an error turn and frees the drawer', async () => {
    const { source, store, socket } = await ready()
    await source.prompt('hi')
    socket.receive({ t: 'error', code: 'prompt_failed', message: 'model unavailable' })
    expect(lastAssistant(store)).toMatchObject({ stopReason: 'error', errorMessage: 'model unavailable' })
    expect(store.getSnapshot().working).toBe(false)
  })

  it('raises a notice for a run that hit a budget but not for tool outcomes', async () => {
    const { store, socket } = await ready()
    socket.receive({ t: 'outcome', outcome: 'ok', toolCallId: 'c1', toolName: 'forecast_pipeline' })
    socket.receive({ t: 'outcome', outcome: 'completed', id: 'user-7' })
    expect(store.getSnapshot().notices).toHaveLength(0)
    socket.receive({ t: 'outcome', outcome: 'budget_turns', id: 'user-7' })
    expect(store.getSnapshot().notices.map(n => n.level)).toEqual(['warning'])
  })
})

describe('approvals', () => {
  const request = { t: 'approval-request', id: 'call-9', toolCallId: 'call-9', toolName: 'run_experiment', args: { model: 'lgbm' }, level: 'dispatch' }

  it('keeps the run busy for the whole approval: the source never reports idle, and answering sends approve', async () => {
    const { source, store, socket } = await ready()
    const seen: boolean[] = []
    store.subscribe(() => seen.push(store.getSnapshot().working))
    await source.prompt('run it')
    socket.receive(request)
    const [question] = store.getSnapshot().questions ?? []
    expect(question).toContain('run_experiment')
    expect(question).toContain('lgbm')
    await source.answer([{ question: question!, answer: 'Yes, go ahead' }])
    expect(socket.sentFrames().at(-1)).toEqual({ t: 'approve', id: 'call-9' })
    expect(store.getSnapshot().questions).toBeNull()
    expect(seen.length).toBeGreaterThan(0)
    expect(seen).not.toContain(false)
    expect(socket.sentFrames().filter(frame => frame.t === 'prompt')).toHaveLength(1)
  })

  it('denies anything that is not a clear yes and passes a free-text reason', async () => {
    const { source, store, socket } = await ready()
    await source.prompt('run it')
    socket.receive(request)
    socket.receive({ ...request, id: 'call-10', toolCallId: 'call-10', args: {} })
    const [first, second] = store.getSnapshot().questions ?? []
    await source.answer([{ question: first!, answer: 'only on the 2024 data' }])
    await source.answer([{ question: second!, answer: 'no' }])
    expect(socket.sentFrames().slice(-2)).toEqual([
      { t: 'deny', id: 'call-9', reason: 'only on the 2024 data' },
      { t: 'deny', id: 'call-10' },
    ])
    expect(store.getSnapshot().working).toBe(true)
  })

  it('drops the question once the gate is closed elsewhere: tool start, run end or reconnect', async () => {
    const { source, store, socket } = await ready()
    await source.prompt('run it')
    socket.receive(request)
    socket.receive(ev({ type: 'tool_execution_start', toolCallId: 'call-9', toolName: 'run_experiment', args: {} }))
    expect(store.getSnapshot().questions).toBeNull()
    expect(store.getSnapshot().working).toBe(true)

    socket.receive(request)
    socket.receive(ev({ type: 'agent_end' }))
    expect(store.getSnapshot().questions).toBeNull()
    expect(store.getSnapshot().working).toBe(false)

    socket.receive(request)
    socket.drop()
    expect(store.getSnapshot().questions).toBeNull()
  })

  it('sends ordinary answers as one prompt with each answer next to its question', async () => {
    const { source, socket } = await ready()
    await source.answer([
      { question: 'Which dataset?', answer: 'Innova' },
      { question: 'Horizon?', answer: '24h' },
    ])
    expect(socket.sentFrames()).toEqual([{ t: 'prompt', text: 'Q: Which dataset?\nA: Innova\n\nQ: Horizon?\nA: 24h' }])
  })
})

describe('connection lifecycle', () => {
  it('holds a prompt until the host has welcomed the socket and sent its snapshot, then marks the agent busy and sends it', async () => {
    const { source, store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    const pending = source.prompt('hello')
    sockets[0]!.receive(welcome())
    await vi.advanceTimersByTimeAsync(10)
    expect(sockets[0]!.sent).toEqual([])
    expect(store.getSnapshot().working).toBe(false)
    sockets[0]!.receive(snapshot())
    await pending
    expect(store.getSnapshot().working).toBe(true)
    expect(sockets[0]!.sentFrames()).toEqual([{ t: 'prompt', text: 'hello' }])
  })

  it('reports an error turn and rejects, so the text is kept, when the host never welcomes', async () => {
    const { source, store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    const refused = expect(source.prompt('hello')).rejects.toThrow(/unreachable/)
    await vi.advanceTimersByTimeAsync(WIRE_READY_TIMEOUT_MS + 1)
    await refused
    expect(sockets[0]!.sent).toEqual([])
    expect(lastAssistant(store)?.stopReason).toBe('error')
    expect(store.getSnapshot().working).toBe(false)
  })

  it('treats a protocol mismatch as terminal: one error turn, socket closed, no retry, prompts refused', async () => {
    const { source, store, sockets, openSocket } = rig()
    await vi.advanceTimersByTimeAsync(0)
    // The last two fixture lines are what the host sends for a `hello.proto` it does not speak.
    for (const line of ndjson('host-frames.ndjson').slice(-2)) sockets[0]!.receive(line)
    sockets[0]!.drop()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(sockets[0]!.closed).toBe(true)
    expect(openSocket).toHaveBeenCalledTimes(1)
    const turns = () => store.getSnapshot().entries.filter(e => e.type === 'message' && e.message.role === 'assistant')
    expect(turns()).toHaveLength(1)
    await expect(source.prompt('anyone there?')).rejects.toThrow(/protocol version/)
    expect(openSocket).toHaveBeenCalledTimes(1)
    expect(sockets[0]!.sent).toEqual([])
    expect(turns()).toHaveLength(2)
  })

  it('does not retry an expired login', async () => {
    const { store, openSocket } = rig(() => 'jwt', open => open.mockRejectedValueOnce(new ApiError(401, { detail: 'Could not validate credentials' })))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(openSocket).toHaveBeenCalledTimes(1)
    expect(lastAssistant(store)?.errorMessage).toMatch(/Sign in again/)
  })

  it('retries a failed ticket request after a backoff, calling for a new ticket each time', async () => {
    const { openSocket } = rig(() => 'jwt', open => open.mockRejectedValueOnce(new ApiError(503, { detail: 'redis down' })))
    await vi.advanceTimersByTimeAsync(999)
    expect(openSocket).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(openSocket).toHaveBeenCalledTimes(2)
  })

  it('gives up after the retry budget with exactly one error turn, and a later prompt starts over', async () => {
    const { source, store, openSocket, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    openSocket.mockImplementation(async () => {
      throw new TypeError('Failed to fetch')
    })
    sockets[0]!.drop()
    await vi.advanceTimersByTimeAsync(120_000)
    expect(openSocket).toHaveBeenCalledTimes(1 + WIRE_MAX_RECONNECTS)
    const turns = () => store.getSnapshot().entries.filter(e => e.type === 'message' && e.message.role === 'assistant')
    expect(turns()).toHaveLength(1)

    openSocket.mockImplementation(async () => {
      const socket = new FakeSocket()
      sockets.push(socket)
      setTimeout(() => handshake(socket), 5)
      return socket as unknown as WireSocket
    })
    const pending = source.prompt('retry')
    await vi.advanceTimersByTimeAsync(10)
    await pending
    expect(sockets.at(-1)!.sentFrames()).toEqual([{ t: 'prompt', text: 'retry' }])
  })

  it('a host bye reconnects once with a fresh ticket', async () => {
    const { sockets, openSocket } = rig()
    await vi.advanceTimersByTimeAsync(0)
    sockets[0]!.receive({ t: 'error', code: 'ticket_invalid', message: 'bad ticket' })
    sockets[0]!.receive({ t: 'bye', reason: 'ticket_invalid' })
    // The host also closes its end; that late close must not schedule a second reconnect.
    sockets[0]!.drop()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(openSocket).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1_500)
    expect(openSocket).toHaveBeenCalledTimes(2)
  })

  it('a reconnect snapshot replaces a half-written reply with what the host really finished', async () => {
    const { store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    handshake(sockets[0]!)
    sockets[0]!.receive(ev({ type: 'agent_start' }))
    sockets[0]!.receive(ev({ type: 'message_end', message: { role: 'user', content: 'Forecast', timestamp: 1, id: 's1:0' } }))
    sockets[0]!.receive(ev({ type: 'message_update', message: { ...assistant('Half a sent'), id: 's1:1' } }))
    expect(store.getSnapshot().stream).not.toBeNull()
    sockets[0]!.drop()
    await vi.advanceTimersByTimeAsync(1_000)

    // While the socket was down the reply ended; the final message is in the transcript.
    const done = { ...assistant('Half a sentence, finished.'), id: 's1:1' }
    handshake(sockets[1]!, { messages: [{ role: 'user', content: 'Forecast', timestamp: 1, id: 's1:0' }, done] })
    const snap = store.getSnapshot()
    expect(snap.working).toBe(false)
    expect(snap.stream).toBeNull()
    expect(snap.entries.map(e => e.id)).toEqual(['s1:0', 's1:1'])
    expect(lastAssistant(store)).toMatchObject({ stopReason: 'stop', content: [{ type: 'text', text: 'Half a sentence, finished.' }] })
  })

  it('resumes a turn still running on the host: busy again, partial reply restored, final message lands once', async () => {
    const { store, sockets } = rig()
    await vi.advanceTimersByTimeAsync(0)
    handshake(sockets[0]!)
    sockets[0]!.drop()
    await vi.advanceTimersByTimeAsync(1_000)
    handshake(sockets[1]!, {
      isStreaming: true,
      messages: [{ role: 'user', content: 'Forecast', timestamp: 1, id: 's1:0' }],
      stream: { ...assistant('Part one'), id: 's1:1' },
    })
    expect(store.getSnapshot().working).toBe(true)
    expect(store.getSnapshot().stream?.content).toEqual([{ type: 'text', text: 'Part one' }])
    sockets[1]!.receive(ev({ type: 'message_update', message: { ...assistant('Part one and two'), id: 's1:1' } }))
    sockets[1]!.receive(ev({ type: 'message_end', message: { ...assistant('Part one and two'), id: 's1:1' } }))
    sockets[1]!.receive(ev({ type: 'agent_end' }))
    const snap = store.getSnapshot()
    expect(snap.entries.map(e => e.id)).toEqual(['s1:0', 's1:1'])
    expect(snap.stream).toBeNull()
    expect(snap.working).toBe(false)
  })

  it('waits for the session token instead of failing when it is not there yet', async () => {
    let token: string | null = null
    const { openSocket } = rig(() => token)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(openSocket).not.toHaveBeenCalled()
    token = 'jwt'
    await vi.advanceTimersByTimeAsync(500)
    expect(openSocket).toHaveBeenCalledTimes(1)
  })

  it('disconnect closes the socket and stops reconnecting', async () => {
    const { sockets, openSocket, disconnect } = rig()
    await vi.advanceTimersByTimeAsync(0)
    disconnect()
    expect(sockets[0]!.closed).toBe(true)
    sockets[0]!.drop()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(openSocket).toHaveBeenCalledTimes(1)
  })

  it('does not keep a socket that finished opening after a disconnect', async () => {
    const { sockets, disconnect } = rig()
    disconnect()
    await vi.advanceTimersByTimeAsync(0)
    expect(sockets[0]!.closed).toBe(true)
  })
})

describe('source selection flag', () => {
  it('uses the wire source unless it is switched off', () => {
    expect(['1', 'true', '', undefined].every(v => isEzcWireSourceEnabled(v))).toBe(true)
    expect(['0', 'false'].some(v => isEzcWireSourceEnabled(v))).toBe(false)
  })
})

describe('ezc-wire ask_user questions', () => {
  const ask = (id: string, question: string, over: Record<string, unknown> = {}) => ({
    t: 'question-request',
    id,
    question,
    options: [{ label: 'TiDE', description: 'native 96 h' }, { label: 'auto' }],
    ...over,
  })

  it('lists the question with its options and issues, once per id, until the host ends it', async () => {
    const { store, socket } = await ready()
    const issues = [{ id: 'tft.rollout', message: 'Horizon too long.' }]
    socket.receive(ask('call-1', 'Which model?', { recommended: 1, confirmIssues: issues }))
    socket.receive(ask('call-1', 'Which model?', { recommended: 1, confirmIssues: issues }))
    expect(store.getSnapshot().questions).toEqual(['Which model?'])
    expect(store.getSnapshot().questionChoices).toEqual({
      'Which model?': { options: [{ label: 'TiDE', description: 'native 96 h' }, { label: 'auto' }], recommended: 1, confirmIssues: issues },
    })

    socket.receive({ t: 'question-end', id: 'call-1' })
    expect(store.getSnapshot().questions).toBeNull()
    expect(store.getSnapshot().questionChoices).toEqual({})
  })

  it('two questions with the same text stay apart, and each is answered by its own id', async () => {
    const { store, socket, source } = await ready()
    socket.receive(ask('call-1', 'Which model?'))
    socket.receive(ask('call-2', 'Which model?'))
    const [first, second] = store.getSnapshot().questions!
    expect(first).toBe('Which model?')
    expect(second).toBe('Which model? [call-2]')

    await source.answer([{ question: second!, answer: 'auto' }])
    expect(socket.sentFrames()).toEqual([{ t: 'answer', id: 'call-2', selected: 'auto' }])
  })

  it('an offered label is sent as selected, anything else as custom text', async () => {
    const { socket, source } = await ready()
    socket.receive(ask('call-1', 'Which model?'))
    await source.answer([{ question: 'Which model?', answer: '  TiDE ' }])
    socket.receive(ask('call-2', 'Which site?'))
    await source.answer([{ question: 'Which site?', answer: ' tide, but smaller ' }])
    expect(socket.sentFrames()).toEqual([
      { t: 'answer', id: 'call-1', selected: 'TiDE' },
      { t: 'answer', id: 'call-2', custom: 'tide, but smaller' },
    ])
  })

  it('the card stays until the host ends the question, and a run end, a new snapshot or a dropped socket clear it', async () => {
    const { store, socket, source } = await ready()
    socket.receive(ask('call-1', 'Which model?'))
    await source.answer([{ question: 'Which model?', answer: 'auto' }])
    expect(store.getSnapshot().questions).toEqual(['Which model?'])

    socket.receive(ev({ type: 'agent_end' }))
    expect(store.getSnapshot().questions).toBeNull()

    socket.receive(ask('call-2', 'Which site?'))
    socket.receive(snapshot())
    expect(store.getSnapshot().questions).toBeNull()

    socket.receive(ask('call-3', 'Which unit?'))
    socket.drop()
    expect(store.getSnapshot().questions).toBeNull()
  })
})
