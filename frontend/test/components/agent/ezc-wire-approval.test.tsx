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

const approval = (id: string) => ({ t: 'approval-request', id, toolCallId: id, toolName: 'run_experiment', args: { model: 'lgbm' }, level: 'dispatch' })

async function mountWithPendingApproval() {
  const sockets: FakeSocket[] = []
  const source = ezcWireSource({
    getToken: () => 'token',
    openSocket: async () => {
      const socket = new FakeSocket()
      sockets.push(socket)
      return socket as unknown as WireSocket
    },
  })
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
  socket.receive({ t: 'snapshot', sessionId: 'user-1-abc', isStreaming: false, messages: [], activeTools: [] })

  await user.type(screen.getByLabelText('Agent message input'), 'run the study{Enter}')
  await waitFor(() => expect(socket.framesOf('prompt')).toHaveLength(1))
  socket.receive(approval('call-1'))
  return { socket, store, user }
}

describe('ezc-wire approvals in the drawer', () => {
  it('shows the card while the run stays busy, and a composer submit queues instead of sending a prompt', async () => {
    const { socket, store, user } = await mountWithPendingApproval()

    expect(await screen.findByRole('tablist', { name: 'Questions' })).toBeInTheDocument()
    expect(store.getSnapshot().working).toBe(true)
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()

    await user.type(screen.getByLabelText('Agent message input'), 'one more thing{Enter}')
    expect(await screen.findByText('1 queued')).toBeInTheDocument()
    expect(socket.framesOf('prompt')).toHaveLength(1)
    expect(store.getSnapshot().working).toBe(true)
  })

  it('answering the card sends approve and keeps the run busy until the host ends it', async () => {
    const { socket, store, user } = await mountWithPendingApproval()
    const question = (await screen.findAllByRole('textbox')).find(el => el.getAttribute('aria-label')?.includes('run_experiment'))!

    await user.type(question, 'yes{Enter}')
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    await waitFor(() => expect(socket.framesOf('approve')).toEqual([{ t: 'approve', id: 'call-1' }]))
    expect(store.getSnapshot().working).toBe(true)
    expect(store.getSnapshot().questions).toBeNull()
  })

  it('Stop while the card is shown sends abort, and the card goes away on agent_end', async () => {
    const { socket, store, user } = await mountWithPendingApproval()
    await screen.findByRole('tablist', { name: 'Questions' })

    await user.click(screen.getByRole('button', { name: 'Stop' }))
    expect(socket.framesOf('abort')).toHaveLength(1)

    socket.receive({ t: 'event', event: { type: 'agent_end' } })
    await waitFor(() => expect(screen.queryByRole('tablist', { name: 'Questions' })).toBeNull())
    expect(store.getSnapshot().working).toBe(false)
  })
})
