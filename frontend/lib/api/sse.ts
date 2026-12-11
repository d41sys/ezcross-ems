import { buildApiUrl } from '@/lib/api-url'
import { ApiError, isValidWorkspaceId, mergeHeaders, readErrorBody } from '@/lib/api/core'

export const DEFAULT_MAX_SSE_BUFFER_CHARS = 4 * 1024 * 1024

/** One dispatched server-sent event. `event` is `message` when the frame names none. */
export interface SseFrame {
  event: string
  data: string
  id: string | null
}

export interface ParseSseOptions {
  /** Maximum buffered characters allowed before failing closed (default: 4 MiB). */
  maxBufferChars?: number
}

export interface ApiStreamOptions extends ParseSseOptions {
  token?: string
  signal?: AbortSignal
  /** Workspace ID — adds X-Workspace-ID header for workspace-scoped endpoints */
  workspaceId?: number
  headers?: HeadersInit
}

function resolveMaxBufferChars(maxBufferChars?: number): number {
  const resolved = maxBufferChars ?? DEFAULT_MAX_SSE_BUFFER_CHARS
  if (typeof resolved !== 'number' || !Number.isSafeInteger(resolved) || resolved <= 0) {
    throw new RangeError('maxBufferChars must be a positive safe integer')
  }
  return resolved
}

interface SseParserState {
  event: string
  id: string | null
  data: string[]
  bufferedFrameChars: number
}

function assertWithinBufferLimit(totalChars: number, maxBufferChars: number): void {
  if (totalChars > maxBufferChars) {
    throw new Error(`SSE buffer exceeded maximum size of ${maxBufferChars} characters`)
  }
}

function processSseLine(
  line: string,
  state: SseParserState,
  maxBufferChars: number,
  pendingBufferChars: number,
): SseFrame | null {
  if (line === '') {
    const frame =
      state.data.length > 0
        ? { event: state.event || 'message', data: state.data.join('\n'), id: state.id }
        : null
    state.event = ''
    state.data = []
    state.bufferedFrameChars = 0
    return frame
  }
  if (!line.startsWith(':')) {
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let val = colon === -1 ? '' : line.slice(colon + 1)
    if (val.startsWith(' ')) val = val.slice(1)
    if (field === 'event') {
      state.bufferedFrameChars += val.length - state.event.length
      state.event = val
    } else if (field === 'data') {
      state.bufferedFrameChars += (state.data.length > 0 ? 1 : 0) + val.length
      state.data.push(val)
    } else if (field === 'id' && !val.includes('\0')) {
      // WHATWG HTML §9.2.6: ignore id fields whose value contains U+0000 NULL.
      state.id = val
    }
  }
  assertWithinBufferLimit(pendingBufferChars + state.bufferedFrameChars, maxBufferChars)
  return null
}

/** Parse a `text/event-stream` body into frames (WHATWG SSE: comments ignored, multi-line data joined by `\n`). */
export async function* parseSse(
  body: ReadableStream<Uint8Array>,
  options: ParseSseOptions = {},
): AsyncGenerator<SseFrame> {
  const maxBufferChars = resolveMaxBufferChars(options.maxBufferChars)
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', { ignoreBOM: true })
  let buffer = ''
  let sawFirstChar = false
  const state: SseParserState = { event: '', id: null, data: [], bufferedFrameChars: 0 }

  const appendDecoded = (text: string): void => {
    let chunk = text
    if (!sawFirstChar && chunk.length > 0) {
      sawFirstChar = true
      if (chunk.startsWith('\uFEFF')) chunk = chunk.slice(1)
    }
    if (chunk.length === 0) return
    assertWithinBufferLimit(buffer.length + chunk.length + state.bufferedFrameChars, maxBufferChars)
    buffer += chunk
  }

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) {
        appendDecoded(decoder.decode())
        if (buffer.length > 0) {
          const eofLines = buffer.split(/\r\n|\n|\r/)
          // Drop the final unterminated fragment; only complete lines (including a held trailing CR) are processed.
          eofLines.pop()
          buffer = ''
          for (const line of eofLines) {
            const frame = processSseLine(line, state, maxBufferChars, buffer.length)
            if (frame) yield frame
          }
        }
        assertWithinBufferLimit(buffer.length + state.bufferedFrameChars, maxBufferChars)
        return
      }
      appendDecoded(decoder.decode(value, { stream: true }))
      // A trailing CR may be the first half of CRLF; hold it until the next chunk or EOF.
      const held = buffer.endsWith('\r') ? '\r' : ''
      const lines = buffer.slice(0, buffer.length - held.length).split(/\r\n|\n|\r/)
      buffer = (lines.pop() ?? '') + held

      for (const line of lines) {
        const frame = processSseLine(line, state, maxBufferChars, buffer.length)
        if (frame) yield frame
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
  options: ApiStreamOptions = {},
): Promise<AsyncGenerator<SseFrame>> {
  const { token, signal, workspaceId, headers, maxBufferChars } = options
  const resolvedMaxBufferChars = resolveMaxBufferChars(maxBufferChars)
  const baseHeaders: Record<string, string> = {
    Accept: 'text/event-stream',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(isValidWorkspaceId(workspaceId) ? { 'X-Workspace-ID': String(workspaceId) } : {}),
  }
  const res = await fetch(buildApiUrl(path), {
    credentials: 'omit',
    signal,
    headers: mergeHeaders(baseHeaders, headers),
  })
  if (!res.ok || !res.body) {
    throw new ApiError(res.status, await readErrorBody(res))
  }
  return parseSse(res.body, { maxBufferChars: resolvedMaxBufferChars })
}
