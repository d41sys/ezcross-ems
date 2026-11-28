import { describe, expect, it, vi } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentDrawer } from '@/components/agent/agent-drawer'
import { AgentProvider } from '@/components/agent/agent-provider'
import { ezcWireSource, type WireSocket } from '@/lib/agent/ezc-wire-source'
import { AgentStore } from '@/lib/agent/store'
import type * as AgentApi from '@/lib/api/agent'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('@/lib/api/agent', async importOriginal => ({
  ...(await importOriginal<typeof AgentApi>()),
  listConversations: vi.fn(async () => []),
}))

class FakeSocket {
  readyState = 1
  sent: Record<string, unknown>[] = []
  #onMessage: ((event: { data: string }) => void)[] = []

  addEventListener(type: string, fn: (event: { data: string }) => void) {
    if (type === 'message') this.#onMessage.push(fn)
  }
  removeEventListener() {}
  send(data: string) {
    this.sent.push(JSON.parse(data) as Record<string, unknown>)
  }
  close() {}
  receive(frame: unknown) {
    act(() => {
      for (const fn of this.#onMessage) fn({ data: JSON.stringify(frame) })
    })
  }
  framesOf(type: string) {
    return this.sent.filter(frame => frame.t === type)
  }
}

const ask = { role: 'user', content: 'Forecast Innova', timestamp: 1, id: 's1:0' }
const reply = {
  role: 'assistant',
  content: [{ type: 'text', text: 'Checking the dataset first.' }],
  model: 'scripted-1',
  stopReason: 'stop',
  timestamp: 2,
  id: 's1:1',
}
const snapshot = (over: Record<string, unknown> = {}) => ({
  t: 'snapshot',
  sessionId: 's1',
  isStreaming: false,
  messages: [ask, reply],
  activeTools: [],
  ...over,
})

/** A drawer that has just been (re)loaded: the host answers hello with welcome + snapshot. */
async function mountReloaded(over: Record<string, unknown> = {}) {
  const sockets: FakeSocket[] = []
  const openSocket = vi.fn(async () => {
    const socket = new FakeSocket()
    sockets.push(socket)
    return socket as unknown as WireSocket
  })
  const source = ezcWireSource({ getToken: () => 'token', openSocket })
  const store = new AgentStore()
  const user = userEvent.setup()
  render(
    <AgentProvider source={source} store={store} initialOpen>
      <AgentDrawer />
    </AgentProvider>,
  )
  await waitFor(() => expect(sockets).toHaveLength(1))
  const socket = sockets[0]!
  socket.receive({ t: 'welcome', proto: 2, state: { isStreaming: false, queuedMessageCount: 0 } })
  socket.receive(snapshot(over))
  return { socket, store, user, openSocket }
}

describe('ezc-wire drawer replay', () => {
  it('a reloaded drawer shows the stored transcript and one approval card, however often the host re-sends it', async () => {
    const approval = { t: 'approval-request', id: 'call-1', toolCallId: 'call-1', toolName: 'run_experiment', args: { model: 'lgbm' }, level: 'dispatch' }
    const { socket } = await mountReloaded({ isStreaming: true })
    socket.receive(approval)
    socket.receive(approval)

    expect(await screen.findByText('Forecast Innova')).toBeInTheDocument()
    expect(screen.getByText('Checking the dataset first.')).toBeInTheDocument()
    expect(screen.getAllByRole('tablist', { name: 'Questions' })).toHaveLength(1)
  })

  it('New conversation sends new_session without reconnecting and clears the drawer when the host confirms', async () => {
    const { socket, user, openSocket } = await mountReloaded()
    await screen.findByText('Forecast Innova')

    await user.click(screen.getByRole('button', { name: 'New conversation' }))
    await waitFor(() => expect(socket.framesOf('new_session')).toHaveLength(1))
    // Nothing is dropped before the host has started the new session.
    expect(screen.getByText('Forecast Innova')).toBeInTheDocument()

    socket.receive(snapshot({ sessionId: 's2', messages: [] }))
    await waitFor(() => expect(screen.queryByText('Forecast Innova')).toBeNull())
    expect(openSocket).toHaveBeenCalledTimes(1)
  })

  it('New conversation while the host refuses keeps the transcript', async () => {
    const { socket, store, user } = await mountReloaded()
    await screen.findByText('Forecast Innova')

    await user.click(screen.getByRole('button', { name: 'New conversation' }))
    await waitFor(() => expect(socket.framesOf('new_session')).toHaveLength(1))
    socket.receive({ t: 'error', code: 'session_busy', message: 'A run is active; stop it first' })

    await waitFor(() => expect(store.getSnapshot().notices.at(-1)?.message).toBe('A run is active; stop it first'))
    expect(screen.getByText('Forecast Innova')).toBeInTheDocument()
    expect(store.getSnapshot().entries).toHaveLength(2)
  })
})
