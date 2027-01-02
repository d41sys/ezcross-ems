import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentProvider, useAgent } from '@/components/agent/agent-provider'
import { AgentComposer } from '@/components/agent/agent-composer'
import { fixtureSource } from '@/components/agent/__fixtures__/source'
import { AgentStore } from '@/lib/agent/store'
import { createConversation, sendMessage } from '@/lib/api/agent'

const session = vi.hoisted(() => ({ user: { accessToken: 'token' } }))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: session }),
}))

vi.mock('@/lib/api/agent', () => ({
  createConversation: vi.fn(async () => ({ id: 7, workspace_id: 1, owner_id: 1, title: '', state: 'collecting', created_at: '', updated_at: '' })),
  sendMessage: vi.fn(async () => ({ messages: [], cards: [], questions: null, plan: null })),
}))

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_EZC_WIRE_SOURCE', '0')
  vi.clearAllMocks()
  session.user.accessToken = 'token'
})

describe('AgentComposer', () => {
  it('creates exactly one conversation on the first send and posts to it', async () => {
    const user = userEvent.setup()
    render(
      <AgentProvider>
        <AgentComposer />
      </AgentProvider>,
    )

    await user.type(screen.getByLabelText('Agent message input'), 'Size a battery for Uppsala Solby')
    await user.click(screen.getByRole('button', { name: /send message/i }))

    await vi.waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(1))
    expect(createConversation).toHaveBeenCalledTimes(1)
    expect(sendMessage).toHaveBeenCalledWith(7, 'Size a battery for Uppsala Solby', 'token')
  })

  it('clears the seeded REST thread when starting a new conversation', async () => {
    const { result } = renderHook(() => useAgent(), {
      wrapper: ({ children }) => <AgentProvider initialConversationId={42}>{children}</AgentProvider>,
    })
    await act(async () => {
      await result.current.send('existing thread')
    })
    expect(sendMessage).toHaveBeenCalledWith(42, 'existing thread', 'token')
    expect(createConversation).not.toHaveBeenCalled()

    await act(() => result.current.newConversation())
    await act(async () => {
      await result.current.send('new thread')
    })
    expect(createConversation).toHaveBeenCalledTimes(1)
    expect(sendMessage).toHaveBeenCalledWith(7, 'new thread', 'token')
  })

  it.each([null, 42])('keeps the seeded thread and uses a refreshed token (initial id: %s)', async initialConversationId => {
    const user = userEvent.setup()
    const store = new AgentStore()
    store.apply({
      t: 'ems',
      kind: 'conversation',
      conversation: { id: 11, workspace_id: 1, owner_id: 1, title: '', state: 'collecting', created_at: '', updated_at: '' },
    })
    const view = (
      <AgentProvider store={store} initialConversationId={initialConversationId}>
        <AgentComposer />
      </AgentProvider>
    )
    const { rerender } = render(view)
    await user.type(screen.getByLabelText('Agent message input'), 'first{Enter}')
    await waitFor(() => expect(sendMessage).toHaveBeenCalledWith(initialConversationId ?? 11, 'first', 'token'))

    session.user.accessToken = 'refreshed-token'
    rerender(
      <AgentProvider store={store} initialConversationId={initialConversationId}>
        <AgentComposer />
      </AgentProvider>,
    )
    await user.type(screen.getByLabelText('Agent message input'), 'second{Enter}')
    await waitFor(() => expect(sendMessage).toHaveBeenCalledWith(initialConversationId ?? 11, 'second', 'refreshed-token'))
    expect(createConversation).not.toHaveBeenCalled()
  })

  it('switches source overrides without disposing the injected store or forgetting the REST thread', async () => {
    const user = userEvent.setup()
    const store = new AgentStore()
    const dispose = vi.spyOn(store, 'dispose')
    const firstSource = fixtureSource([])
    const secondSource = fixtureSource([])
    const connect = vi.spyOn(firstSource, 'connect')
    const { rerender, unmount } = render(
      <AgentProvider source={firstSource} store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    await user.type(screen.getByLabelText('Agent message input'), 'first override{Enter}')
    expect(firstSource.calls).toContainEqual({ method: 'prompt', args: ['first override'] })
    expect(connect).toHaveBeenCalledTimes(1)
    expect(createConversation).not.toHaveBeenCalled()

    rerender(
      <AgentProvider source={secondSource} store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    await user.type(screen.getByLabelText('Agent message input'), 'second override{Enter}')
    expect(secondSource.calls).toContainEqual({ method: 'prompt', args: ['second override'] })

    rerender(
      <AgentProvider store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    await user.type(screen.getByLabelText('Agent message input'), 'REST first{Enter}')
    await waitFor(() => expect(sendMessage).toHaveBeenCalledWith(7, 'REST first', 'token'))

    rerender(
      <AgentProvider source={firstSource} store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    rerender(
      <AgentProvider store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    await user.type(screen.getByLabelText('Agent message input'), 'REST second{Enter}')
    await waitFor(() => expect(sendMessage).toHaveBeenCalledWith(7, 'REST second', 'token'))
    expect(createConversation).toHaveBeenCalledTimes(1)
    unmount()
    expect(dispose).not.toHaveBeenCalled()
  })
})

describe('AgentComposer with a streaming source', () => {
  const working = () => {
    const store = new AgentStore()
    store.apply({ t: 'event', event: { type: 'agent_start' } })
    return store
  }

  it('does not send Enter during IME composition, sends after compositionend', async () => {
    const source = fixtureSource([])
    render(
      <AgentProvider source={source}>
        <AgentComposer />
      </AgentProvider>,
    )
    const input = screen.getByLabelText('Agent message input')
    fireEvent.compositionStart(input)
    fireEvent.change(input, { target: { value: 'Việt' } })
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229, isComposing: true })
    fireEvent.compositionEnd(input)
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
    expect(source.calls.filter(c => c.method === 'prompt')).toHaveLength(0)
    await act(() => new Promise(r => setTimeout(r, 1)))
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
    await waitFor(() => expect(source.calls).toContainEqual({ method: 'prompt', args: ['Việt'] }))
  })

  it('shows Stop while working and aborts the source', async () => {
    const source = fixtureSource([])
    render(
      <AgentProvider source={source} store={working()}>
        <AgentComposer />
      </AgentProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(source.calls.map(c => c.method)).toContain('abort'))
  })

  it('shows no Stop when the source cannot abort', () => {
    const source = { ...fixtureSource([]), capabilities: { abort: false, stream: false } }
    render(
      <AgentProvider source={source} store={working()}>
        <AgentComposer />
      </AgentProvider>,
    )
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    expect(screen.getByRole('button', { name: /send message/i })).toBeDisabled()
  })

  it('queues while working and sends the next one after agent_end', async () => {
    const source = fixtureSource([])
    const store = working()
    render(
      <AgentProvider source={source} store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    const input = screen.getByLabelText('Agent message input')
    for (const text of ['first', 'second']) {
      fireEvent.change(input, { target: { value: text } })
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
    }
    expect(screen.getByText('2 queued')).toBeInTheDocument()
    expect(store.getSnapshot().queuedCount).toBe(2)
    fireEvent.click(screen.getByRole('button', { name: 'Remove queued message: first' }))
    expect(screen.getByText('1 queued')).toBeInTheDocument()
    expect(source.calls.some(c => c.method === 'prompt')).toBe(false)
    act(() => store.apply({ t: 'event', event: { type: 'agent_end' } }))
    await waitFor(() => expect(source.calls).toContainEqual({ method: 'prompt', args: ['second'] }))
    expect(store.getSnapshot().queuedCount).toBe(0)
  })

  const queueTwo = () => {
    const input = screen.getByLabelText('Agent message input')
    for (const text of ['first', 'second']) {
      fireEvent.change(input, { target: { value: text } })
      fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
    }
  }

  it('gives the text back when it could not be sent', async () => {
    const source = fixtureSource([])
    source.prompt = vi.fn().mockRejectedValue(new Error('unreachable'))
    render(
      <AgentProvider source={source}>
        <AgentComposer />
      </AgentProvider>,
    )
    const input = screen.getByLabelText('Agent message input')
    fireEvent.change(input, { target: { value: 'Size a battery' } })
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 })
    await waitFor(() => expect(source.prompt).toHaveBeenCalled())
    await waitFor(() => expect(input).toHaveValue('Size a battery'))
  })

  it('pauses the queue after a throwing send instead of retrying', async () => {
    const source = fixtureSource([])
    const prompt = vi.fn().mockRejectedValue(new Error('429'))
    source.prompt = prompt
    const store = working()
    render(
      <AgentProvider source={source} store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    queueTwo()
    act(() => store.apply({ t: 'event', event: { type: 'agent_end' } }))
    expect(await screen.findByText('Queue paused')).toBeInTheDocument()
    expect(prompt).toHaveBeenCalledTimes(1)
    act(() => store.apply({ t: 'event', event: { type: 'agent_start' } }))
    act(() => store.apply({ t: 'event', event: { type: 'agent_end' } }))
    await act(() => {
      return new Promise<void>((resolve) => setTimeout(resolve, 10))
    })
    expect(prompt).toHaveBeenCalledTimes(1)
    expect(store.getSnapshot().queuedCount).toBe(2)
  })

  it('does not drain after an error turn; Send next resumes one message', async () => {
    const source = fixtureSource([])
    const store = working()
    render(
      <AgentProvider source={source} store={store}>
        <AgentComposer />
      </AgentProvider>,
    )
    queueTwo()
    act(() => {
      store.apply({
        t: 'event',
        event: {
          type: 'message_end',
          message: { role: 'assistant', id: 'turn_err', content: [], stopReason: 'error', timestamp: 0 },
        },
      })
      store.apply({ t: 'event', event: { type: 'agent_end' } })
    })
    expect(await screen.findByText('Queue paused')).toBeInTheDocument()
    expect(source.calls.some(c => c.method === 'prompt')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Send next' }))
    await waitFor(() => expect(source.calls).toContainEqual({ method: 'prompt', args: ['first'] }))
    await waitFor(() => expect(source.calls).toContainEqual({ method: 'prompt', args: ['second'] }))
    expect(screen.queryByText('Queue paused')).toBeNull()
  })
})
