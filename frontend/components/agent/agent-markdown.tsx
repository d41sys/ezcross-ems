'use client'

/**
 * Safe Markdown for agent text. Raw HTML is shown as text, links are filtered to
 * http/https/mailto/relative, images degrade to links, GFM tables are on.
 *
 * While a reply streams, a block that has not changed is not drawn again and a new word is only
 * added after the ones before it, so nothing that can be read moves. `openui-lang` fences render
 * as interface (`answer-ui`).
 */
import { Marked, type MarkedToken, type Token, type Tokens } from 'marked'
import dynamic from 'next/dynamic'
import { createContext, memo, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow, Text } from '@/components/ui'
import { ANSWER_UI_FENCE, drawableMarkdown } from '@/lib/agent/heal-markdown'
import { cn } from '@/lib/utils'

const loadAnswerUi = () => import('./answer-ui/answer-ui').then(module => module.AnswerUi)
const AnswerUi = dynamic(loadAnswerUi, { ssr: false })

/** Loads what draws interface while the agent still works, so its first part does not hold up the text. */
export function preloadAnswerUi(): void {
  void loadAnswerUi()
}

const md = new Marked({ gfm: true, breaks: true })

const ENTITIES: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' }

function decodeEntities(raw: string): string {
  return raw.replace(/&(?:(amp|lt|gt|quot|apos|nbsp)|#(\d+)|#x([0-9a-f]+));/gi, (match, name?: string, dec?: string, hex?: string) => {
    if (name) return ENTITIES[name.toLowerCase()]!
    const code = dec ? Number(dec) : Number.parseInt(hex!, 16)
    return code <= 0x10ffff ? String.fromCodePoint(code) : match
  })
}

/** Allow http, https, mailto and relative URLs only; resolves the scheme as the browser would. */
function safeHref(href: string): string | null {
  const trimmed = decodeEntities(href.trim())
  let protocol: string
  try {
    ;({ protocol } = new URL(trimmed, 'https://relative.invalid/'))
  } catch {
    return null
  }
  return protocol === 'https:' || protocol === 'http:' || protocol === 'mailto:' ? trimmed : null
}

/** `null`: finished text. Otherwise the text streams, and what mounts under `arriving` fades in. */
const StreamContext = createContext<'present' | 'arriving' | null>(null)

/** The class that fades in what appears while the reply is written. It goes once the reply is finished. */
export function useArriving(): string | undefined {
  const stream = useContext(StreamContext)
  const [arriving] = useState(stream === 'arriving')
  return arriving && stream !== null ? 'agent-word' : undefined
}

function Word({ children }: { children: string }) {
  return <span className={useArriving()}>{children}</span>
}

/**
 * Text as words while it streams, so that a new word leaves the ones before it alone. They stay words
 * when it is finished: putting plain text in their place would undo what the reader has marked.
 */
function Words({ children }: { children: string }): ReactNode {
  const streaming = useContext(StreamContext) !== null
  const [asWords] = useState(streaming)
  if (!asWords) return children
  return children.match(/\S+\s*|\s+/g)?.map((word, i) => <Word key={i}>{word}</Word>)
}

function Inline({ tokens }: { tokens: readonly Token[] | undefined }): ReactNode {
  return tokens?.map((token, i) => <InlineToken key={i} token={token as MarkedToken} />)
}

function SafeLink({ href, title, children }: { href: string; title?: string | null; children: ReactNode }) {
  const url = safeHref(href)
  if (url === null) return children
  return (
    <a href={url} title={title ?? undefined} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  )
}

function InlineToken({ token }: { token: MarkedToken }): ReactNode {
  switch (token.type) {
    case 'strong':
      return <strong><Inline tokens={token.tokens} /></strong>
    case 'em':
      return <em><Inline tokens={token.tokens} /></em>
    case 'del':
      return <del><Inline tokens={token.tokens} /></del>
    case 'codespan':
      return <code><Words>{token.text}</Words></code>
    case 'br':
      return <br />
    case 'link':
      return <SafeLink href={token.href} title={token.title}><Inline tokens={token.tokens} /></SafeLink>
    case 'image':
      return <SafeLink href={token.href} title={token.title}>{token.text || token.href}</SafeLink>
    case 'checkbox':
      return token.checked ? '☑ ' : '☐ '
    case 'text':
      return token.tokens ? <Inline tokens={token.tokens} /> : <Words>{decodeEntities(token.text)}</Words>
    default:
      return 'text' in token ? <Words>{decodeEntities(token.text)}</Words> : null
  }
}

function ListItem({ item }: { item: Tokens.ListItem }) {
  return (
    <li className={useArriving()}>
      <Blocks tokens={item.tokens} />
    </li>
  )
}

const NUMBER = /^[-+−≈~<>]?\s*[\d.,\s]*\d\s*(?:%|[a-z€$/²³°·]{1,8})?$/i
/** Narrowest and widest column, in characters. */
const COLUMN_CH = { min: 6, max: 26 }
/** Side padding of a cell, in characters. */
const CELL_PADDING_CH = 3.5

/**
 * Column widths follow the header and the first row only. Both are there when the table appears, so a
 * later row can never move a column.
 */
function MarkdownTable({ token }: { token: Tokens.Table }) {
  const columns = token.header.map((cell, i) => {
    const first = token.rows[0]?.[i]?.text ?? ''
    const chars = Math.min(COLUMN_CH.max, Math.max(COLUMN_CH.min, cell.text.length, first.length)) + CELL_PADDING_CH
    return { chars, right: cell.align === 'right' || (cell.align === null && NUMBER.test(first)), center: cell.align === 'center' }
  })
  const total = columns.reduce((sum, column) => sum + column.chars, 0)
  const cellClass = (i: number) => cn('h-auto px-3 py-1.5 whitespace-normal', columns[i]?.center && 'text-center')
  return (
    <div data-slot="markdown-table" className={useArriving()}>
      <Table scrollable={false} className="table-fixed" style={{ minWidth: `${Math.round(total * 0.85)}ch` }}>
        <colgroup>
          {columns.map((column, i) => (
            <col key={i} style={{ width: `${((column.chars / total) * 100).toFixed(2)}%` }} />
          ))}
        </colgroup>
        <TableHeader>
          <TableRow>
            {token.header.map((cell, i) => (
              <TableHead key={i} numeric={columns[i]!.right} className={cn(cellClass(i), 'align-bottom')}>
                <Inline tokens={cell.tokens} />
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {token.rows.map((row, i) => (
            <MarkdownRow key={i}>
              {row.map((cell, j) => (
                <TableCell key={j} numeric={columns[j]?.right} className={cn(cellClass(j), 'align-top')}>
                  <StreamContext.Provider value={null}>
                    <Inline tokens={cell.tokens} />
                  </StreamContext.Provider>
                </TableCell>
              ))}
            </MarkdownRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

/** A row arrives as a whole; its cells do not fade on their own. */
function MarkdownRow({ children }: { children: ReactNode }) {
  return <TableRow className={useArriving()}>{children}</TableRow>
}

function BlockToken({ token }: { token: MarkedToken }): ReactNode {
  switch (token.type) {
    case 'space':
    case 'def':
      return null
    case 'heading': {
      const Heading = `h${token.depth}` as 'h1'
      return <Heading><Inline tokens={token.tokens} /></Heading>
    }
    case 'paragraph':
      return <p><Inline tokens={token.tokens} /></p>
    case 'list': {
      const items = token.items.map((item, i) => <ListItem key={i} item={item} />)
      return token.ordered ? <ol start={token.start === '' ? undefined : token.start}>{items}</ol> : <ul>{items}</ul>
    }
    case 'blockquote':
      return <blockquote><Blocks tokens={token.tokens} /></blockquote>
    case 'table':
      return <MarkdownTable token={token} />
    case 'hr':
      return <hr />
    case 'code':
      return isInterface(token) ? <UiFence source={token.text} /> : <pre><code>{token.text}</code></pre>
    case 'html':
      return <Words>{decodeEntities(token.text)}</Words>
    default:
      return <InlineToken token={token} />
  }
}

const isInterface = (token: Token) => token.type === 'code' && token.lang === ANSWER_UI_FENCE

/** Runs of text and the interface between them: the look of text must not reach into the interface. */
function sectionsOf(tokens: readonly Token[]): { interface: boolean; tokens: Token[] }[] {
  const sections: { interface: boolean; tokens: Token[] }[] = []
  for (const token of tokens) {
    if (token.type === 'space') continue
    const kind = isInterface(token)
    const last = sections.at(-1)
    if (last?.interface === kind) last.tokens.push(token)
    else sections.push({ interface: kind, tokens: [token] })
  }
  return sections
}

function UiFence({ source }: { source: string }) {
  return <AnswerUi source={source} streaming={useContext(StreamContext) !== null} />
}

/** A block is drawn again only when its source changes. */
const Block = memo(BlockToken, (prev, next) => prev.token.raw === next.token.raw && prev.token.type === next.token.type)

function Blocks({ tokens }: { tokens: readonly Token[] }): ReactNode {
  return tokens.map((token, i) => <Block key={i} token={token as MarkedToken} />)
}

const PROSE_CLASS = cn(
  '[&_p]:my-2.5 [&>:first-child]:mt-0 [&>:last-child]:mb-0',
  '[&_a]:text-(--accent-text) [&_a]:underline [&_a]:underline-offset-2',
  '[&_strong]:font-semibold [&_em]:italic',
  '[&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-5 [&_li]:my-0.5',
  '[&_:is(h1,h2,h3)]:mt-5 [&_:is(h1,h2,h3)]:mb-1.5 [&_:is(h1,h2,h3)]:font-semibold [&_:is(h1,h2,h3)]:text-balance',
  '[&_li]:marker:text-(--text-muted)',
  '[&_blockquote]:my-2.5 [&_blockquote]:rounded-md [&_blockquote]:bg-(--surface-subtle) [&_blockquote]:px-3 [&_blockquote]:py-2 [&_blockquote]:text-(--text-soft)',
  '[&_blockquote>:first-child]:mt-0 [&_blockquote>:last-child]:mb-0',
  '[&_:not(pre)>code]:rounded [&_:not(pre)>code]:bg-(--surface-subtle) [&_:not(pre)>code]:px-1 [&_:not(pre)>code]:font-mono [&_:not(pre)>code]:text-[0.9em]',
  '[&_pre]:my-2.5 [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-(--surface-subtle) [&_pre]:p-3 [&_pre]:font-mono [&_pre]:text-xs',
  '[&_[data-slot=markdown-table]]:my-3',
  '[&_hr]:my-3 [&_hr]:border-(--border-default)',
)

interface AgentMarkdownProps {
  text: string
  /** The reply is still being written: `text` is what has been revealed of it. */
  streaming?: boolean
  className?: string
}

export const AgentMarkdown = memo(function AgentMarkdown({ text, streaming = false, className }: AgentMarkdownProps): ReactNode {
  const { sections, hasLinks } = useMemo(() => {
    const tokens = md.lexer(streaming ? drawableMarkdown(text) : text)
    return { sections: sectionsOf(tokens), hasLinks: Object.keys(tokens.links).length > 0 }
  }, [text, streaming])
  // What is there when the component mounts has already appeared, in the row this one takes over from.
  const [mounted, setMounted] = useState(false)
  useEffect(() => {
    const frame = requestAnimationFrame(() => setMounted(true))
    return () => cancelAnimationFrame(frame)
  }, [])
  // A link reference may stand after the text that uses it, so the finished text is drawn afresh once.
  const redraw = !streaming && hasLinks

  return (
    <StreamContext.Provider value={streaming ? (mounted ? 'arriving' : 'present') : null}>
      <Text
        key={redraw ? 'finished' : 'text'}
        as="div"
        variant="body"
        leading="relaxed"
        className={cn('flex min-w-0 flex-col gap-3 break-words text-(--text-default)', className)}
      >
        {sections.map((section, i) => (
          <div key={i} className={cn('min-w-0 empty:hidden', !section.interface && PROSE_CLASS)}>
            <Blocks tokens={section.tokens} />
          </div>
        ))}
      </Text>
    </StreamContext.Provider>
  )
})
