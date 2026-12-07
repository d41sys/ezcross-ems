import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiFetch, apiFetchBlob, mergeHeaders } from '@/lib/api/core'
import {
  DEFAULT_MAX_SSE_BUFFER_CHARS,
  apiStream,
  parseSse,
  type SseFrame,
} from '@/lib/api/sse'

function streamFromBytes(...chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk)
      controller.close()
    },
  })
}

function streamFromStrings(...chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return streamFromBytes(...chunks.map((chunk) => encoder.encode(chunk)))
}

async function collect(frames: AsyncGenerator<SseFrame>): Promise<SseFrame[]> {
  const out: SseFrame[] = []
  for await (const frame of frames) out.push(frame)
  return out
}

describe('mergeHeaders', () => {
  it('merges plain objects, Headers instances, and tuple arrays into a plain object', () => {
    const fromHeaders = mergeHeaders(
      { 'Content-Type': 'application/json', Authorization: 'Bearer tok' },
      new Headers({ 'X-Trace-Id': 'abc-123' }),
    )
    expect(fromHeaders).toEqual({
      'Content-Type': 'application/json',
      Authorization: 'Bearer tok',
      'x-trace-id': 'abc-123',
    })

    const fromTuples = mergeHeaders(
      { 'Content-Type': 'application/json' },
      [
        ['X-One', '1'],
        ['X-Two', '2'],
      ],
    )
    expect(fromTuples).toEqual({
      'Content-Type': 'application/json',
      'X-One': '1',
      'X-Two': '2',
    })
  })

  it('deduplicates header names case-insensitively with later values winning', () => {
    const merged = mergeHeaders(
      { 'Content-Type': 'application/json', Accept: 'application/json' },
      { 'content-type': 'text/plain', ACCEPT: 'text/csv' },
    )
    expect(merged).toEqual({
      'content-type': 'text/plain',
      ACCEPT: 'text/csv',
    })
    expect(Object.keys(merged)).toHaveLength(2)

    const fromHeadersOverride = mergeHeaders(
      { 'Content-Type': 'application/json' },
      new Headers({ 'Content-Type': 'text/plain' }),
    )
    expect(fromHeadersOverride).toEqual({ 'content-type': 'text/plain' })
    expect(Object.keys(fromHeadersOverride)).toHaveLength(1)
  })
})

describe('apiFetch & apiFetchBlob hardening', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('preserves caller headers passed as a Headers instance and overrides Content-Type case-insensitively', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    const callerHeaders = new Headers()
    callerHeaders.set('X-Request-ID', 'req-42')
    callerHeaders.set('Content-Type', 'text/plain')

    await apiFetch('/items', { token: 'jwt', headers: callerHeaders })

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    const sent = init.headers as Record<string, string>
    expect(sent['Authorization']).toBe('Bearer jwt')
    expect(sent['x-request-id']).toBe('req-42')
    expect(sent['content-type']).toBe('text/plain')
    expect(sent['Content-Type']).toBeUndefined()
  })

  it('preserves caller headers passed as [string, string][] tuples', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    await apiFetch('/items', {
      headers: [
        ['X-Custom', 'hello'],
        ['content-type', 'application/merge-patch+json'],
      ],
    })

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    const sent = init.headers as Record<string, string>
    expect(sent).toEqual({
      'X-Custom': 'hello',
      'content-type': 'application/merge-patch+json',
    })
  })

  it('validates workspaceId as a positive integer before setting X-Workspace-ID', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 })),
    )
    vi.stubGlobal('fetch', fetchMock)

    for (const invalid of [0, -3, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
      await apiFetch('/items', { workspaceId: invalid })
      const [, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1] as [string, RequestInit]
      expect((init.headers as Record<string, string>)['X-Workspace-ID']).toBeUndefined()
    }

    await apiFetch('/items', { workspaceId: 17 })
    const [, validInit] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1] as [string, RequestInit]
    expect((validInit.headers as Record<string, string>)['X-Workspace-ID']).toBe('17')
  })

  it('returns null without calling res.json() for 204, 205, and Content-Length: 0 responses', async () => {
    const jsonSpy = vi.fn().mockRejectedValue(new SyntaxError('Unexpected end of JSON input'))

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 204,
        statusText: 'No Content',
        headers: new Headers(),
        json: jsonSpy,
      } as unknown as Response),
    )
    expect(await apiFetch('/a')).toBeNull()

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 205,
        statusText: 'Reset Content',
        headers: new Headers(),
        json: jsonSpy,
      } as unknown as Response),
    )
    expect(await apiFetch('/b')).toBeNull()

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        statusText: 'OK',
        headers: new Headers({ 'Content-Length': '0' }),
        json: jsonSpy,
      } as unknown as Response),
    )
    expect(await apiFetch('/c')).toBeNull()
    expect(jsonSpy).not.toHaveBeenCalled()
  })

  it('merges HeadersInit and validates workspaceId in apiFetchBlob', async () => {
    const blob = new Blob(['csv,data\n1,2\n'], { type: 'text/csv' })
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      statusText: 'OK',
      blob: () => Promise.resolve(blob),
    } as unknown as Response)
    vi.stubGlobal('fetch', fetchMock)

    const result = await apiFetchBlob('/export', {
      token: 'tok',
      workspaceId: 9,
      headers: new Headers({ Accept: 'text/csv', 'X-Export': 'full' }),
    })

    expect(result).toBe(blob)
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(init.headers).toEqual({
      Authorization: 'Bearer tok',
      'X-Workspace-ID': '9',
      accept: 'text/csv',
      'x-export': 'full',
    })

    await apiFetchBlob('/export', {
      workspaceId: -2,
      headers: [['Accept', 'application/octet-stream']],
    })
    const [, secondInit] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(secondInit.headers).toEqual({ Accept: 'application/octet-stream' })
  })

  it('handles non-JSON error responses cleanly in apiFetch and apiFetchBlob', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('<html>Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' })),
    )

    await expect(apiFetch('/broken')).rejects.toMatchObject({
      name: 'ApiError',
      status: 502,
      message: 'Bad Gateway',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('plain error', { status: 503, statusText: '' })),
    )

    await expect(apiFetchBlob('/broken-blob')).rejects.toMatchObject({
      name: 'ApiError',
      status: 503,
      message: 'API error 503',
    })
  })
})

describe('ApiError detail parsing', () => {
  it('trims non-empty string detail and falls back on blank string detail', () => {
    expect(new ApiError(400, { detail: '  Invalid query  ' }).message).toBe('Invalid query')
    expect(new ApiError(400, { detail: '' }).message).toBe('API error 400')
    expect(new ApiError(400, { detail: '   \t\n  ' }).message).toBe('API error 400')
  })

  it('formats FastAPI 422 validation error arrays cleanly', () => {
    const err = new ApiError(422, {
      detail: [
        { type: 'missing', loc: ['body', 'email'], msg: 'Field required' },
        { type: 'greater_than', loc: ['body', 'items', 0, 'power_kw'], msg: 'Input should be greater than 0' },
      ],
    })
    expect(err.message).toBe(
      'body.email: Field required; body.items.0.power_kw: Input should be greater than 0',
    )

    const noLocErr = new ApiError(422, {
      detail: [{ msg: 'Invalid date range' }, { msg: 'Missing profile' }],
    })
    expect(noLocErr.message).toBe('Invalid date range; Missing profile')
  })

  it('falls back to status message for empty/malformed detail arrays and non-string detail', () => {
    expect(new ApiError(422, { detail: [] }).message).toBe('API error 422')
    expect(new ApiError(422, { detail: [{ msg: '   ' }, null, 123] }).message).toBe('API error 422')
    expect(new ApiError(500, { detail: null }).message).toBe('API error 500')
    expect(new ApiError(500, { detail: { nested: true } }).message).toBe('API error 500')
    expect(new ApiError(500, null).message).toBe('API error 500')
  })
})

describe('parseSse WHATWG §9.2.6 compliance & buffer protection', () => {
  it('strips a single leading U+FEFF UTF-8 BOM in one chunk and when split across bytes', async () => {
    const singleChunk = await collect(
      parseSse(streamFromStrings('\uFEFFevent: progress\ndata: 50\n\n')),
    )
    expect(singleChunk).toEqual([{ event: 'progress', data: '50', id: null }])

    const encoder = new TextEncoder()
    const splitBom = await collect(
      parseSse(
        streamFromBytes(
          new Uint8Array([0xef]),
          new Uint8Array([0xbb]),
          new Uint8Array([0xbf]),
          encoder.encode('event: progress\ndata: 75\n\n'),
        ),
      ),
    )
    expect(splitBom).toEqual([{ event: 'progress', data: '75', id: null }])

    // Only one leading BOM is stripped; a second BOM stays part of the first field name.
    const doubleBom = await collect(
      parseSse(streamFromStrings('\uFEFF\uFEFFevent: progress\ndata: 90\n\n')),
    )
    expect(doubleBom).toEqual([{ event: 'message', data: '90', id: null }])
  })

  it('ignores id fields containing NUL (\\0) while preserving prior valid ids', async () => {
    const frames = await collect(
      parseSse(
        streamFromStrings(
          'id: bad\0initial\ndata: zero\n\n',
          'id: 101\ndata: one\n\n',
          'id: corrupt\0id\ndata: two\n\n',
          'id: 102\ndata: three\n\n',
        ),
      ),
    )

    expect(frames).toEqual([
      { event: 'message', data: 'zero', id: null },
      { event: 'message', data: 'one', id: '101' },
      { event: 'message', data: 'two', id: '101' },
      { event: 'message', data: 'three', id: '102' },
    ])
  })

  it('flushes held trailing CR on EOF for blank-line dispatch without dispatching unterminated frames', async () => {
    const crlfThenCr = await collect(parseSse(streamFromStrings('data: hi\r\n\r')))
    expect(crlfThenCr).toEqual([{ event: 'message', data: 'hi', id: null }])

    const doubleCr = await collect(parseSse(streamFromStrings('data: hi\r\r')))
    expect(doubleCr).toEqual([{ event: 'message', data: 'hi', id: null }])

    const splitCrlfThenCr = await collect(parseSse(streamFromStrings('data: hi\r', '\n\r')))
    expect(splitCrlfThenCr).toEqual([{ event: 'message', data: 'hi', id: null }])

    const singleTrailingCr = await collect(parseSse(streamFromStrings('data: hi\r')))
    expect(singleTrailingCr).toEqual([])

    const unterminated = await collect(parseSse(streamFromStrings('data: hi')))
    expect(unterminated).toEqual([])
  })

  it('handles multi-byte UTF-8 split across chunks and incomplete trailing bytes at EOF', async () => {
    const encoder = new TextEncoder()
    // '€' is 0xE2 0x82 0xAC
    const frames = await collect(
      parseSse(
        streamFromBytes(
          encoder.encode('data: price '),
          new Uint8Array([0xe2]),
          new Uint8Array([0x82, 0xac]),
          encoder.encode('\n\n'),
          // Trailing incomplete UTF-8 sequence with no terminating blank line should flush cleanly and be ignored.
          new Uint8Array([0xe2]),
        ),
      ),
    )

    expect(frames).toEqual([{ event: 'message', data: 'price €', id: null }])
  })

  it('fails closed and cancels the reader when buffer exceeds maxBufferChars', async () => {
    const cancelSpy = vi.fn()
    const encoder = new TextEncoder()
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('data: ' + 'a'.repeat(20)))
        controller.enqueue(encoder.encode('b'.repeat(20)))
      },
      cancel: cancelSpy,
    })

    await expect(collect(parseSse(stream, { maxBufferChars: 32 }))).rejects.toThrow(
      /SSE buffer exceeded/,
    )
    expect(cancelSpy).toHaveBeenCalledTimes(1)
  })

  it('enforces maxBufferChars across multi-line data frames and resets on frame dispatch', async () => {
    const cancelSpy = vi.fn()
    const encoder = new TextEncoder()
    const multiLineDosStream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let i = 0; i < 100; i += 1) {
          controller.enqueue(encoder.encode('data: ' + 'a'.repeat(20) + '\n'))
        }
        controller.enqueue(encoder.encode('\n'))
        controller.close()
      },
      cancel: cancelSpy,
    })

    await expect(
      collect(parseSse(multiLineDosStream, { maxBufferChars: 32 })),
    ).rejects.toThrow('SSE buffer exceeded maximum size of 32 characters')
    expect(cancelSpy).toHaveBeenCalledTimes(1)

    // Combined event + data within one frame must also count toward maxBufferChars.
    await expect(
      collect(
        parseSse(
          streamFromStrings('event: ' + 'e'.repeat(18) + '\n', 'data: ' + 'd'.repeat(18) + '\n\n'),
          { maxBufferChars: 32 },
        ),
      ),
    ).rejects.toThrow('SSE buffer exceeded maximum size of 32 characters')

    // Repeated empty data lines must also fail closed via accumulated newline separators.
    await expect(
      collect(
        parseSse(
          streamFromStrings(...Array.from({ length: 20 }, () => 'data:\n')),
          { maxBufferChars: 16 },
        ),
      ),
    ).rejects.toThrow('SSE buffer exceeded maximum size of 16 characters')

    // Normal multi-frame streams whose individual frames stay within maxBufferChars continue to succeed.
    const multiFrameChunks = [
      'event: ignored\n\n',
      ...Array.from({ length: 10 }, (_, i) => `event: tick\ndata: frame-${i}\n\n`),
      'event: step\n',
      'data: ok\n\n',
    ]
    const frames = await collect(
      parseSse(streamFromStrings(...multiFrameChunks), { maxBufferChars: 32 }),
    )
    expect(frames).toEqual([
      ...Array.from({ length: 10 }, (_, i) => ({
        event: 'tick',
        data: `frame-${i}`,
        id: null,
      })),
      { event: 'step', data: 'ok', id: null },
    ])
  })

  it('validates maxBufferChars as a positive safe integer', async () => {
    expect(DEFAULT_MAX_SSE_BUFFER_CHARS).toBe(4 * 1024 * 1024)

    for (const invalid of [0, -1, 1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.MAX_SAFE_INTEGER + 1]) {
      await expect(
        collect(parseSse(streamFromStrings('data: ok\n\n'), { maxBufferChars: invalid })),
      ).rejects.toBeInstanceOf(RangeError)
    }
  })
})

describe('apiStream hardening', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('supports workspaceId, HeadersInit merging, and maxBufferChars forwarding', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(streamFromStrings('\uFEFFevent: tick\ndata: 1\r\n\r')),
    )
    vi.stubGlobal('fetch', fetchMock)

    const frames = await collect(
      await apiStream('/api/v1/runs/9/stream', {
        token: 'jwt-1',
        workspaceId: 12,
        headers: new Headers({ 'X-Client': 'web', Accept: 'text/event-stream; charset=utf-8' }),
        maxBufferChars: 1024,
      }),
    )

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(init.headers).toEqual({
      Authorization: 'Bearer jwt-1',
      'X-Workspace-ID': '12',
      'x-client': 'web',
      accept: 'text/event-stream; charset=utf-8',
    })
    expect(frames).toEqual([{ event: 'tick', data: '1', id: null }])
  })

  it('omits X-Workspace-ID when workspaceId is invalid and rejects invalid maxBufferChars before fetch', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(streamFromStrings('data: ok\n\n')))
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiStream('/api/v1/stream', { maxBufferChars: 0 })).rejects.toBeInstanceOf(RangeError)
    expect(fetchMock).not.toHaveBeenCalled()

    await collect(await apiStream('/api/v1/stream', { workspaceId: 0 }))
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect((init.headers as Record<string, string>)['X-Workspace-ID']).toBeUndefined()
  })

  it('throws ApiError cleanly on non-JSON error responses or missing response body', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('Upstream error', { status: 502, statusText: 'Bad Gateway' })),
    )

    await expect(apiStream('/api/v1/stream')).rejects.toMatchObject({
      name: 'ApiError',
      status: 502,
      message: 'Bad Gateway',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        statusText: 'OK',
        body: null,
        json: () => Promise.reject(new SyntaxError('empty')),
      } as unknown as Response),
    )

    await expect(apiStream('/api/v1/stream')).rejects.toBeInstanceOf(ApiError)
  })
})
