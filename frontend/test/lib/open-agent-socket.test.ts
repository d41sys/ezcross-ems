import { afterEach, describe, expect, it, vi } from 'vitest'
import { WIRE_PROTO } from '@/lib/agent/generated/ezc-wire.js'
import { openAgentSocket } from '@/lib/api/agent'

class FakeWebSocket {
  static OPEN = 1
  readyState = FakeWebSocket.OPEN
  sent: string[] = []
  listeners = new Map<string, Set<(ev?: unknown) => void>>()

  constructor(public url: string) {
    queueMicrotask(() => this.emit('open'))
  }

  addEventListener(type: string, fn: (ev?: unknown) => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set())
    this.listeners.get(type)!.add(fn)
  }

  removeEventListener(type: string, fn: (ev?: unknown) => void) {
    this.listeners.get(type)?.delete(fn)
  }

  send(data: string) {
    this.sent.push(data)
  }

  close() {}

  emit(type: string) {
    for (const fn of this.listeners.get(type) ?? []) fn({})
  }
}

describe('openAgentSocket', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('POSTs a ticket then opens WS and sends hello', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 201,
        json: async () => ({ ticket: 'tkt_test_1', expires_in: 60 }),
      }),
    )

    const ws = (await openAgentSocket({
      token: 'jwt-user',
      serverUrl: 'ws://ezc.test:8787',
      name: 'drawer',
      WebSocketImpl: FakeWebSocket as unknown as typeof WebSocket,
    })) as unknown as FakeWebSocket

    expect(ws.url).toBe('ws://ezc.test:8787')
    expect(ws.sent).toHaveLength(1)
    const hello = JSON.parse(ws.sent[0]!) as {
      t: string
      proto: number
      ticket: string
      name?: string
    }
    expect(hello).toEqual({
      t: 'hello',
      proto: WIRE_PROTO,
      ticket: 'tkt_test_1',
      name: 'drawer',
    })

    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>
    expect(fetchMock).toHaveBeenCalled()
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(String(url)).toContain('/api/v1/agent/ws-ticket')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-user')
  })

  it('rejects when the socket fails to open', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 201,
        json: async () => ({ ticket: 'tkt_x', expires_in: 60 }),
      }),
    )
    class FailWs {
      static OPEN = 1
      readyState = 0
      sent: string[] = []
      listeners = new Map<string, Set<(ev?: unknown) => void>>()
      constructor(public url: string) {
        queueMicrotask(() => this.emit('error'))
      }
      addEventListener(type: string, fn: (ev?: unknown) => void) {
        if (!this.listeners.has(type)) this.listeners.set(type, new Set())
        this.listeners.get(type)!.add(fn)
      }
      removeEventListener(type: string, fn: (ev?: unknown) => void) {
        this.listeners.get(type)?.delete(fn)
      }
      send(data: string) {
        this.sent.push(data)
      }
      close() {}
      emit(type: string) {
        for (const fn of this.listeners.get(type) ?? []) fn({})
      }
    }

    await expect(
      openAgentSocket({
        token: 'jwt',
        serverUrl: 'ws://bad',
        WebSocketImpl: FailWs as unknown as typeof WebSocket,
      }),
    ).rejects.toThrow(/Failed to open agent socket/)
  })
})
