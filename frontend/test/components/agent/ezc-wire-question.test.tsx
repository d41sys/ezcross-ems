import { describe, expect, it, vi } from 'vitest'
import { act, render, screen, waitFor, within } from '@testing-library/react'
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

const MODEL_QUESTION = 'Which model should I use?'
const modelQuestion = (id: string) => ({
  t: 'question-request',
  id,
  question: MODEL_QUESTION,
  options: [{ label: 'TiDE', description: 'native 96 h horizon' }, { label: 'auto' }],
  recommended: 0,
})
const CONFIRM_QUESTION = 'Accept these pre-flight issues?'
const confirmQuestion = (id: string) => ({
  t: 'question-request',
  id,
  question: CONFIRM_QUESTION,
  options: [{ label: 'Accept' }, { label: "Don't accept" }],
  confirmIssues: [{ id: 'tft.rollout', message: "The 72 h horizon is longer than TFT's native 24 h." }],
})

async function mount() {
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
  await user.type(screen.getByLabelText('Agent message input'), 'pick a model{Enter}')
  await waitFor(() => expect(socket.framesOf('prompt')).toHaveLength(1))
  return { socket, store, user }
}

describe('ezc-wire ask_user questions in the drawer', () => {
  it('shows the question with its options, and picking one sends it as the answer', async () => {
    const { socket, store, user } = await mount()
    socket.receive(modelQuestion('call-1'))

    const options = within(await screen.findByRole('group', { name: 'Options' }))
    expect(options.getByRole('button', { name: /TiDE.*\(recommended\).*native 96 h horizon/ })).toBeInTheDocument()
    await user.click(options.getByRole('button', { name: 'auto' }))

    await waitFor(() => expect(socket.framesOf('answer')).toEqual([{ t: 'answer', id: 'call-1', selected: 'auto' }]))
    // The run stays parked until the host ends the question.
    expect(store.getSnapshot().working).toBe(true)
    socket.receive({ t: 'question-end', id: 'call-1' })
    await waitFor(() => expect(store.getSnapshot().questions).toBeNull())
    expect(screen.queryByRole('group', { name: 'Options' })).toBeNull()
  })

  it('a typed answer goes out as custom text', async () => {
    const { socket, user } = await mount()
    socket.receive(modelQuestion('call-1'))

    await user.type(await screen.findByLabelText(MODEL_QUESTION), 'the one from last week{Enter}')
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    await waitFor(() => expect(socket.framesOf('answer')).toEqual([{ t: 'answer', id: 'call-1', custom: 'the one from last week' }]))
  })

  it('a confirm question lists the issues above Accept / Don\'t accept', async () => {
    const { socket, user } = await mount()
    socket.receive(confirmQuestion('call-2'))

    const issues = within(await screen.findByRole('list', { name: 'Issues to accept' }))
    expect(issues.getByText('tft.rollout')).toBeInTheDocument()
    expect(issues.getByText(/72 h horizon is longer than TFT's native 24 h/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: "Don't accept" }))

    await waitFor(() => expect(socket.framesOf('answer')).toEqual([{ t: 'answer', id: 'call-2', selected: "Don't accept" }]))
  })

  it('the host re-sending an open question shows one card, and an answer in another tab removes it', async () => {
    const { socket, store } = await mount()
    socket.receive(modelQuestion('call-1'))
    socket.receive(modelQuestion('call-1'))
    await screen.findByRole('group', { name: 'Options' })
    expect(store.getSnapshot().questions).toEqual([MODEL_QUESTION])
    expect(screen.getAllByRole('tablist', { name: 'Questions' })).toHaveLength(1)

    socket.receive({ t: 'question-end', id: 'call-1' })
    await waitFor(() => expect(screen.queryByRole('tablist', { name: 'Questions' })).toBeNull())
  })
})
