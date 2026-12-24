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

const state = (signIn?: Record<string, string>) => ({ isStreaming: false, queuedMessageCount: 0, ...(signIn ? { signIn } : {}) })

async function mount(signIn?: Record<string, string>) {
  const sent: Record<string, unknown>[] = []
  let onMessage: ((event: { data: string }) => void) | undefined
  const socket = {
    readyState: 1,
    addEventListener: (type: string, fn: (event: { data: string }) => void) => {
      if (type === 'message') onMessage = fn
    },
    removeEventListener: () => {},
    send: (data: string) => sent.push(JSON.parse(data) as Record<string, unknown>),
    close: () => {},
  } as unknown as WireSocket
  const store = new AgentStore()
  render(
    <AgentProvider source={ezcWireSource({ getToken: () => 'token', openSocket: async () => socket })} store={store} initialOpen>
      <AgentDrawer />
    </AgentProvider>,
  )
  await waitFor(() => expect(onMessage).toBeDefined())
  const receive = (frame: unknown) => act(() => onMessage?.({ data: JSON.stringify(frame) }))
  receive({ t: 'welcome', proto: 2, state: state(signIn) })
  receive({ t: 'snapshot', sessionId: 'user-1-abc', isStreaming: false, messages: [], activeTools: [] })
  return { receive, sent, store }
}

describe('model account sign-in in the drawer', () => {
  it('offers the sign-in, follows its progress and closes once it is done', async () => {
    const { receive, sent } = await mount({ account: 'ChatGPT', status: 'required' })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))
    await waitFor(() => expect(sent).toContainEqual({ t: 'sign_in' }))

    receive({ t: 'state', state: state({ account: 'ChatGPT', status: 'pending' }) })
    expect(screen.getByRole('button', { name: 'Open the page again' })).toBeInTheDocument()
    receive({ t: 'state', state: state({ account: 'ChatGPT', status: 'required', error: 'denied' }) })
    expect(screen.getByRole('alert')).toHaveTextContent('denied')
    receive({ t: 'state', state: state() })
    expect(screen.queryByRole('button', { name: /ChatGPT|page again/ })).toBeNull()
  })

  it('shows nothing for a model that needs no sign-in, and survives a new conversation when it does', async () => {
    const { receive, store } = await mount()
    expect(screen.queryByRole('region', { name: 'ChatGPT sign-in' })).toBeNull()
    receive({ t: 'state', state: state({ account: 'ChatGPT', status: 'required' }) })
    act(() => store.reset())
    expect(screen.getByRole('button', { name: 'Continue with ChatGPT' })).toBeInTheDocument()
  })
})
