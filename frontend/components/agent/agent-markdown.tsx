// Adapted from oh-my-pi collab-web packages/collab-web/src/components/transcript/Markdown.tsx (MIT, © Mario Zechner / Stencil Labs)
'use client'

/**
 * Safe Markdown for agent text. Raw HTML is always escaped, links are filtered
 * to http/https/mailto/relative, images degrade to links, GFM tables are on.
 *
 * Code fences render as escaped `<pre><code>` styled with tokens, NOT through
 * `CodeBlock`: the output is a single HTML string so the streaming renderer can
 * reuse a frozen prefix byte-for-byte (same output as the non-streaming path).
 * Splitting tokens into React nodes would break that invariant and re-render
 * every fence on each streamed token.
 */
import { Marked, Renderer, type Token } from 'marked'
import { memo, useMemo, useState, type ReactNode } from 'react'
import { Text } from '@/components/ui'
import { STREAM_CARET } from '@/lib/agent/heal-markdown'
import { cn } from '@/lib/utils'

function escapeHtml(s: string): string {
  return s
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

function unescapeHtml(raw: string): string {
  const cp = (v: number): string => {
    if (Number.isFinite(v) && v >= 0 && v <= 0x10ffff) {
      try {
        return String.fromCodePoint(v)
      } catch {}
    }
    return ''
  }
  return raw.replace(/&(amp|lt|gt|quot|apos|nbsp|#\d+|#x[0-9a-fA-F]+);/gi, (match, entity: string) => {
    const lower = entity.toLowerCase()
    switch (lower) {
      case 'nbsp':
        return ' '
      case 'lt':
        return '<'
      case 'gt':
        return '>'
      case 'quot':
        return '"'
      case 'apos':
        return "'"
      case 'amp':
        return '&'
      default:
        if (lower.startsWith('#x')) return cp(Number.parseInt(lower.slice(2), 16))
        if (lower.startsWith('#')) return cp(Number(lower.slice(1)))
        return match
    }
  })
}

/** Allow http, https, mailto and relative URLs only; resolves the scheme as the browser would. */
function safeHref(href: string): string | null {
  const trimmed = unescapeHtml(href.trim())
  let protocol: string
  try {
    ;({ protocol } = new URL(trimmed, 'https://relative.invalid/'))
  } catch {
    return null
  }
  if (protocol === 'https:' || protocol === 'http:' || protocol === 'mailto:') return trimmed
  return null
}

function anchor(url: string, title: string | null | undefined, inner: string): string {
  const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
  return `<a href="${escapeHtml(url)}"${titleAttr} target="_blank" rel="noopener noreferrer">${inner}</a>`
}

const md = new Marked({
  gfm: true,
  breaks: true,
  renderer: {
    // The frame scrolls, so the table itself keeps its row layout and full width.
    table(token) {
      return `<div data-slot="markdown-table">${Renderer.prototype.table.call(this, token)}</div>`
    },
    // Raw HTML (block + inline) is escaped, never emitted.
    html({ text }) {
      return escapeHtml(unescapeHtml(text))
    },
    link({ href, title, tokens }) {
      const inner = this.parser.parseInline(tokens)
      const url = safeHref(href)
      return url === null ? inner : anchor(url, title, inner)
    },
    image({ href, title, text }) {
      const label = escapeHtml(text || href)
      const url = safeHref(href)
      return url === null ? label : anchor(url, title, label)
    },
  },
})

function renderMarkdown(text: string): string {
  try {
    return md.parse(text, { async: false })
  } catch {
    return escapeHtml(text)
  }
}

/** Rendered leading blocks of streaming text: `source` ends on a stable block boundary. */
export interface FrozenMarkdownPrefix {
  readonly source: string
  readonly html: string
}

const NO_PREFIX: FrozenMarkdownPrefix = { source: '', html: '' }
const WHITESPACE_LINE = /[^\S\n]*(\n|$)/y

/**
 * Leading tokens ending on a blank-line break no append can move. Lists never
 * freeze at their trailing blank line (a later indented line may continue them).
 */
function stableTokenCount(src: string, tokens: readonly Token[]): { count: number; end: number } {
  let pos = 0
  let count = 0
  let end = 0
  for (let i = 0; i < tokens.length; i++) {
    const raw = tokens[i]!.raw
    const tokenEnd = pos + raw.length
    if (raw.endsWith('\n\n') && tokenEnd < src.length) {
      const next = src.charCodeAt(tokenEnd)
      WHITESPACE_LINE.lastIndex = tokenEnd
      const prev = i > 0 ? tokens[i - 1] : undefined
      if (
        next !== 0x20 &&
        next !== 0x0a &&
        WHITESPACE_LINE.exec(src) === null &&
        tokens[i]!.type !== 'list' &&
        prev?.type !== 'list'
      ) {
        count = i + 1
        end = tokenEnd
      }
    }
    pos = tokenEnd
  }
  return { count, end }
}

/**
 * Renders streaming `text`, reusing `prefix` when `text` extends it. Output
 * equals the non-streaming render; anything the split can't reproduce
 * (reference definitions, `\r`) renders the whole text.
 */
export function renderStreamingMarkdown(
  text: string,
  prefix: FrozenMarkdownPrefix,
): { html: string; prefix: FrozenMarkdownPrefix } {
  if (text.includes('\r')) return { html: renderMarkdown(text), prefix: NO_PREFIX }
  const src = text.includes('\t') ? text.replaceAll('\t', '    ') : text
  const base = src.length > prefix.source.length && src.startsWith(prefix.source) ? prefix : NO_PREFIX
  const rest = base.source.length === 0 ? src : src.slice(base.source.length)
  try {
    const tokens = md.lexer(rest)
    if (Object.keys(tokens.links).length > 0) {
      return { html: base === NO_PREFIX ? md.parser(tokens) : renderMarkdown(text), prefix: NO_PREFIX }
    }
    const { count, end } = stableTokenCount(rest, tokens)
    if (count === 0) return { html: base.html + md.parser(tokens), prefix: base }
    const frozen: FrozenMarkdownPrefix = {
      source: src.slice(0, base.source.length + end),
      html: base.html + md.parser(tokens.slice(0, count)),
    }
    return { html: frozen.html + md.parser(tokens.slice(count)), prefix: frozen }
  } catch {
    return { html: renderMarkdown(text), prefix: NO_PREFIX }
  }
}

export { renderMarkdown as renderAgentMarkdown }

const MARKDOWN_CLASS = cn(
  'min-w-0 break-words text-(--text-default)',
  '[&_p]:my-2.5 [&>:first-child]:mt-0 [&>:last-child]:mb-0',
  '[&_a]:text-(--accent-text) [&_a]:underline [&_a]:underline-offset-2',
  '[&_strong]:font-semibold [&_em]:italic',
  '[&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-5 [&_li]:my-0.5',
  '[&_:is(h1,h2,h3)]:mt-5 [&_:is(h1,h2,h3)]:mb-1.5 [&_:is(h1,h2,h3)]:font-semibold [&_:is(h1,h2,h3)]:text-balance',
  '[&_li]:marker:text-(--text-muted)',
  '[&_blockquote]:my-2.5 [&_blockquote]:rounded-md [&_blockquote]:bg-(--surface-subtle) [&_blockquote]:px-3 [&_blockquote]:py-2 [&_blockquote]:text-(--text-soft)',
  '[&_:not(pre)>code]:rounded [&_:not(pre)>code]:bg-(--surface-subtle) [&_:not(pre)>code]:px-1 [&_:not(pre)>code]:font-mono [&_:not(pre)>code]:text-[0.9em]',
  '[&_pre]:my-2.5 [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-(--surface-subtle) [&_pre]:p-3 [&_pre]:font-mono [&_pre]:text-xs',
  '[&_[data-slot=markdown-table]]:my-3 [&_[data-slot=markdown-table]]:overflow-x-auto [&_[data-slot=markdown-table]]:rounded-md [&_[data-slot=markdown-table]]:border [&_[data-slot=markdown-table]]:border-(--border-default)',
  '[&_table]:w-full [&_table]:border-collapse [&_table]:text-xs [&_table]:tabular-nums',
  '[&_th]:px-3 [&_th]:py-1.5 [&_th:not([align])]:text-left [&_th]:font-medium [&_th]:text-(--text-muted)',
  '[&_td]:border-t [&_td]:border-(--border-subtle) [&_td]:px-3 [&_td]:py-1.5',
  '[&_hr]:my-3 [&_hr]:border-(--border-default)',
)

/**
 * Streaming caret: a small accent dot after the last character. Each token
 * re-creates the span, restarting the delayed fade-in, so the dot only shows
 * once the reveal has stalled for 250ms; then it breathes. Reduced motion: static.
 */
const CARET_SPAN = `<span class="ml-[0.2em] inline-block size-[0.5em] rounded-full bg-(--accent-text) align-middle animate-[fade-in_200ms_ease-out_250ms_both,agent-caret-breathe_1.2s_ease-in-out_450ms_infinite] motion-reduce:animate-none" data-slot="agent-caret" aria-hidden="true"></span>`

/**
 * Swaps the first {@link STREAM_CARET} in rendered `html` for the caret span and
 * drops any others. A sentinel that ended up inside a tag (link href, fence info
 * string) is removed and the caret appended after the content instead.
 */
export function placeStreamCaret(html: string): string {
  const at = html.indexOf(STREAM_CARET)
  if (at === -1) return html
  const insideTag = html.lastIndexOf('<', at) > html.lastIndexOf('>', at)
  const stripped = (s: string) => s.replaceAll(STREAM_CARET, '')
  if (insideTag) return stripped(html) + CARET_SPAN
  return stripped(html.slice(0, at)) + CARET_SPAN + stripped(html.slice(at + 1))
}

/** Words the reveal is passing over, in characters counted back from the end of the text. */
export interface RevealTail {
  /** Distance from the end to where the solid text ends. */
  open: number
  /** Distance from the end to the reveal; below 0 once it has run past the end. */
  head: number
  /** Length over which a word goes from clear to solid. */
  edge: number
}

const TAG_OR_TEXT = /<[^>]*>|[^<]+/g

/**
 * Gives the last words of rendered `html` the opacity their distance behind the reveal calls for, and
 * lifts them into place with it. The state lives in the markup, not in an animation, because every
 * token replaces the markup.
 */
export function fadeTail(html: string, { open, head, edge }: RevealTail): string {
  if (open <= 0) return html
  // Text is escaped, so `<` only ever starts a tag. Markup is longer than the text it wraps.
  let cut = html.lastIndexOf('<', html.length - open * 2)
  const pieces: string[] = []
  let left = 0
  for (;;) {
    pieces.length = 0
    left = 0
    for (const [piece] of html.slice(Math.max(cut, 0)).matchAll(TAG_OR_TEXT)) {
      pieces.push(piece)
      if (piece[0] !== '<') left += piece.length
    }
    if (left >= open || cut <= 0) break
    cut = html.lastIndexOf('<', cut - 200)
  }
  let out = html.slice(0, Math.max(cut, 0))
  for (const piece of pieces) {
    if (piece[0] === '<') {
      out += piece
      continue
    }
    out += piece.replaceAll(/\S+/g, (word, at: number) => {
      const start = left - at
      const solid = start > open ? 1 : Math.min(1, Math.max(0, (start - head) / edge))
      if (solid === 1) return word
      const drop = ((1 - solid) * 5).toFixed(1)
      return `<span class="inline-block" style="opacity:${solid.toFixed(2)};transform:translateY(${drop}px)">${word}</span>`
    })
    left -= piece.length
  }
  return out
}

interface AgentMarkdownProps {
  text: string
  className?: string
}

export const AgentMarkdown = memo(function AgentMarkdown({ text, className }: AgentMarkdownProps): ReactNode {
  const html = useMemo(() => renderMarkdown(text), [text])
  return <Text as="div" variant="body" leading="relaxed" className={cn(MARKDOWN_CLASS, className)} dangerouslySetInnerHTML={{ __html: html }} />
})

/**
 * {@link AgentMarkdown} for still-streaming text: settled blocks render once. Same output for the same text.
 * A trailing {@link STREAM_CARET} (see `healWithStreamCaret`) renders as the caret dot, and the words
 * under `tail` are still fading in.
 */
export const StreamingAgentMarkdown = memo(function StreamingAgentMarkdown({
  text,
  tail,
  className,
}: AgentMarkdownProps & { tail?: RevealTail }): ReactNode {
  // Cache the frozen prefix across renders with the "adjust state while rendering" pattern
  // (React docs: storing information from previous renders); refs may not be read in render.
  const [cache, setCache] = useState(() => ({ text, ...renderStreamingMarkdown(text, NO_PREFIX) }))
  let current = cache
  if (cache.text !== text) {
    current = { text, ...renderStreamingMarkdown(text, cache.prefix) }
    setCache(current)
  }
  const placed = placeStreamCaret(current.html)
  const html = tail ? fadeTail(placed, tail) : placed
  return <Text as="div" variant="body" leading="relaxed" className={cn(MARKDOWN_CLASS, className)} dangerouslySetInnerHTML={{ __html: html }} />
})
