import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/api/core'
import { apiStream, parseSse, type SseFrame } from '@/lib/api/sse'

function streamOf(...chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
}

async function collect(frames: AsyncGenerator<SseFrame>): Promise<SseFrame[]> {
  const out: SseFrame[] = []
  for await (const frame of frames) out.push(frame)
  return out
}

describe('parseSse', () => {
  it('joins a frame split across two chunks', async () => {
    const frames = await collect(parseSse(streamOf('data: {"progress"', ': 40}\n\ndata: next\n\n')))

    expect(frames).toEqual([
      { event: 'message', data: '{"progress": 40}', id: null },
      { event: 'message', data: 'next', id: null },
    ])
  })

  it('joins multi-line data with newlines', async () => {
    const frames = await collect(parseSse(streamOf('data: one\ndata: two\ndata:three\n\n')))

    expect(frames).toEqual([{ event: 'message', data: 'one\ntwo\nthree', id: null }])
  })

  it('reads a named event and its id', async () => {
    const frames = await collect(parseSse(streamOf('id: 7\nevent: done\ndata: {"done":true}\n\n')))

    expect(frames).toEqual([{ event: 'done', data: '{"done":true}', id: '7' }])
  })

  it('ignores comment lines and does not dispatch a frame without data', async () => {
    const frames = await collect(parseSse(streamOf(': keep-alive\n\n', ': hello\ndata: x\n\n')))

    expect(frames).toEqual([{ event: 'message', data: 'x', id: null }])
  })

  it('handles CRLF split across chunks', async () => {
    const frames = await collect(parseSse(streamOf('data: a\r', '\ndata: b\r\n\r\n')))

    expect(frames).toEqual([{ event: 'message', data: 'a\nb', id: null }])
  })
})

describe('apiStream', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sends the token in the Authorization header, never in the URL', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(streamOf('data: hi\n\n')))
    vi.stubGlobal('fetch', fetchMock)

    const frames = await collect(await apiStream('/api/v1/experiments/5/stream', { token: 'secret-jwt' }))

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toMatch(/\/api\/v1\/experiments\/5\/stream$/)
    expect(url).not.toContain('secret-jwt')
    expect(init.headers).toMatchObject({ Authorization: 'Bearer secret-jwt', Accept: 'text/event-stream' })
    expect(frames).toEqual([{ event: 'message', data: 'hi', id: null }])
  })

  it('rejects with ApiError on a non-2xx response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'Invalid token' }), { status: 401 })),
    )

    await expect(apiStream('/api/v1/experiments/5/stream', { token: 'bad' })).rejects.toBeInstanceOf(ApiError)
  })
})
