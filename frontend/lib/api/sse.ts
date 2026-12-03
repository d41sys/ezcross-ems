import { buildApiUrl } from '@/lib/api-url'
import { ApiError } from '@/lib/api/core'

/** One dispatched server-sent event. `event` is `message` when the frame names none. */
export interface SseFrame {
  event: string
  data: string
  id: string | null
}

/** Parse a `text/event-stream` body into frames (WHATWG SSE: comments ignored, multi-line data joined by `\n`). */
export async function* parseSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseFrame> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let event = ''
  let id: string | null = null
  let data: string[] = []

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return
      buffer += decoder.decode(value, { stream: true })
      // A trailing CR may be the first half of CRLF; hold it until the next chunk.
      const held = buffer.endsWith('\r') ? '\r' : ''
      const lines = buffer.slice(0, buffer.length - held.length).split(/\r\n|\n|\r/)
      buffer = (lines.pop() ?? '') + held

      for (const line of lines) {
        if (line === '') {
          if (data.length > 0) yield { event: event || 'message', data: data.join('\n'), id }
          event = ''
          data = []
        } else if (!line.startsWith(':')) {
          const colon = line.indexOf(':')
          const field = colon === -1 ? line : line.slice(0, colon)
          let val = colon === -1 ? '' : line.slice(colon + 1)
          if (val.startsWith(' ')) val = val.slice(1)
          if (field === 'event') event = val
          else if (field === 'data') data.push(val)
          else if (field === 'id') id = val
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined)
  }
}

/**
 * Open a server-sent-event stream with `Authorization: Bearer <token>` (EventSource cannot send headers,
 * and a token in the URL leaks into logs and history). Resolves once the response is accepted; the frames
 * end when the server closes the stream. Rejects with `ApiError` on a non-2xx response and with the usual
 * `AbortError` when `signal` aborts.
 */
export async function apiStream(
  path: string,
  options: { token?: string; signal?: AbortSignal } = {},
): Promise<AsyncGenerator<SseFrame>> {
  const { token, signal } = options
  const res = await fetch(buildApiUrl(path), {
    credentials: 'omit',
    signal,
    headers: {
      Accept: 'text/event-stream',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  })
  if (!res.ok || !res.body) {
    const body: unknown = await res.json().catch(() => ({ detail: res.statusText }))
    throw new ApiError(res.status, body)
  }
  return parseSse(res.body)
}
