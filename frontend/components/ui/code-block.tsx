'use client'

import * as React from 'react'
import * as TabsPrimitive from '@radix-ui/react-tabs'
import { Check, Copy } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Text } from './text'

export type CodeBlockLanguage =
  | 'json'
  | 'bash'
  | 'sh'
  | 'shell'
  | 'curl'
  | 'python'
  | 'py'
  | 'ts'
  | 'tsx'
  | 'js'
  | 'jsx'
  | 'typescript'
  | 'javascript'
  | (string & {})

export interface CodeBlockTab {
  label: string
  code: string
  language?: CodeBlockLanguage
  filename?: string
  footer?: React.ReactNode | string | string[]
}

export interface CodeBlockProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Single-code mode: raw code string */
  code?: string
  /** Single-code mode: language for highlighting */
  language?: CodeBlockLanguage
  /** Tabbed mode: list of tabs */
  tabs?: CodeBlockTab[]
  /** Optional file name displayed in the header */
  filename?: string
  /** Optional decorative 3 neutral dots mimicking window controls */
  dots?: boolean
  /** Optional footer meta row. If string[], items are separated by " · " */
  footer?: React.ReactNode | string | string[]
  /** Whether the copy button is shown (default: true) */
  copyable?: boolean
  /** Initial tab index in tabbed mode */
  initialTab?: number
  /** Active tab change callback */
  onTabChange?: (index: number) => void
  /** Class name for the outer frame */
  className?: string
  /** Class name for the <pre> body */
  bodyClassName?: string
}

type TokenType = 'comment' | 'string' | 'keyword' | 'number' | 'punct' | 'plain'

interface Token {
  type: TokenType
  text: string
}

const PUNCT = String.raw`(?<punct>[{}\[\]()<>,;:.=+\-*/%!?&|^~@]+)`
const NUMBER = String.raw`(?<number>-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)`

/** One regex per language family; named groups decide the token type. */
const GRAMMARS: Record<string, RegExp> = {
  json: new RegExp(
    [String.raw`(?<plain>"(?:\\.|[^"\\])*"(?=\s*:))`, String.raw`(?<string>"(?:\\.|[^"\\])*")`, String.raw`(?<keyword>\b(?:true|false|null)\b)`, NUMBER, PUNCT].join('|'),
    'g',
  ),
  shell: new RegExp(
    [
      String.raw`(?<comment>#[^\r\n]*)`,
      String.raw`(?<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')`,
      String.raw`(?<keyword>\b(?:curl|bash|sh|zsh|npm|pnpm|yarn|bun|git|sudo|cd|ls|echo|export|cat|grep|awk|sed|mkdir|rm|cp|mv|chmod|chown|touch|find|head|tail|source|if|then|else|elif|fi|case|esac|for|while|do|done|in|return|exit)\b|--?[a-zA-Z][\w-]*)`,
      NUMBER,
      String.raw`(?<punct>[|&;<>(){}\[\]=\\]+)`,
    ].join('|'),
    'g',
  ),
  python: new RegExp(
    [
      String.raw`(?<comment>#[^\r\n]*)`,
      String.raw`(?<string>"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')`,
      String.raw`(?<keyword>\b(?:def|class|import|from|as|return|yield|if|elif|else|for|while|break|continue|try|except|finally|raise|with|pass|lambda|async|await|assert|global|nonlocal|in|is|not|and|or|True|False|None)\b)`,
      NUMBER,
      PUNCT,
    ].join('|'),
    'g',
  ),
  script: new RegExp(
    [
      String.raw`(?<comment>\/\/[^\r\n]*|\/\*[\s\S]*?\*\/)`,
      String.raw`(?<string>` + '`(?:\\\\.|[^`\\\\])*`' + String.raw`|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')`,
      String.raw`(?<keyword>\b(?:import|export|from|default|as|const|let|var|function|return|yield|if|else|switch|case|break|continue|for|while|do|try|catch|finally|throw|class|interface|type|extends|implements|new|this|super|typeof|instanceof|void|delete|in|of|async|await|true|false|null|undefined)\b)`,
      NUMBER,
      PUNCT,
    ].join('|'),
    'g',
  ),
}

const LANGUAGE_GRAMMAR: Record<string, keyof typeof GRAMMARS> = {
  json: 'json',
  bash: 'shell',
  sh: 'shell',
  shell: 'shell',
  curl: 'shell',
  python: 'python',
  py: 'python',
  ts: 'script',
  tsx: 'script',
  js: 'script',
  jsx: 'script',
  typescript: 'script',
  javascript: 'script',
}

function tokenize(code: string, language: string): Token[] {
  const grammar = LANGUAGE_GRAMMAR[language.toLowerCase()]
  if (!grammar) return [{ type: 'plain', text: code }]

  const regex = new RegExp(GRAMMARS[grammar])
  const tokens: Token[] = []
  let lastIndex = 0
  for (const match of code.matchAll(regex)) {
    if (match.index > lastIndex) tokens.push({ type: 'plain', text: code.slice(lastIndex, match.index) })
    const groups = match.groups ?? {}
    const type = (Object.keys(groups).find((name) => groups[name] !== undefined) ?? 'plain') as TokenType
    tokens.push({ type, text: match[0] })
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < code.length) tokens.push({ type: 'plain', text: code.slice(lastIndex) })
  return tokens
}

/** Calm token palette: brand keywords, warm strings, violet numbers, quiet punctuation. */
const tokenClasses: Record<TokenType, string> = {
  comment: 'italic text-(--text-muted)',
  string: 'text-(--warning-foreground)',
  keyword: 'text-(--accent-text)',
  number: 'text-(--status-violet)',
  punct: 'text-(--text-soft)',
  plain: 'text-(--text-default)',
}

function CodeBody({ code, language, className }: { code: string; language: string; className?: string }) {
  const tokens = React.useMemo(() => tokenize(code, language), [code, language])
  return (
    <pre className={cn('m-0 overflow-x-auto p-4 text-numeric text-[13px] leading-[1.7]', className)}>
      <code>
        {tokens.map((token, index) => (
          <span key={index} className={tokenClasses[token.type]}>
            {token.text}
          </span>
        ))}
      </code>
    </pre>
  )
}

function Footer({ footer }: { footer: CodeBlockProps['footer'] }) {
  if (!footer) return null
  return (
    <div className="border-t border-(--border-subtle) px-4 py-2.5 text-eyebrow-sm text-(--text-muted)">
      {Array.isArray(footer)
        ? footer.map((item, idx) => (
            <React.Fragment key={idx}>
              {idx > 0 && <span aria-hidden="true"> · </span>}
              <Text as="span" tone="muted" className="text-eyebrow-sm leading-normal">{item}</Text>
            </React.Fragment>
          ))
        : footer}
    </div>
  )
}

export const CodeBlock = React.forwardRef<HTMLDivElement, CodeBlockProps>(
  (
    {
      code: singleCode = '',
      language: singleLanguage = 'json',
      tabs,
      filename: singleFilename,
      dots = false,
      footer: singleFooter,
      copyable = true,
      initialTab = 0,
      onTabChange,
      className,
      bodyClassName,
      ...props
    },
    ref,
  ) => {
    const hasTabs = Array.isArray(tabs) && tabs.length > 0
    const [activeTabIdx, setActiveTabIdx] = React.useState(initialTab)
    const [copied, setCopied] = React.useState(false)

    const activeTab = hasTabs ? tabs[activeTabIdx] : null
    const currentCode = activeTab ? activeTab.code : singleCode
    const currentLabel = activeTab?.label ?? singleFilename ?? singleLanguage

    React.useEffect(() => {
      if (!copied) return
      const timer = window.setTimeout(() => setCopied(false), 1500)
      return () => window.clearTimeout(timer)
    }, [copied])

    const handleCopy = async () => {
      if (!currentCode) return
      try {
        await navigator.clipboard.writeText(currentCode)
        setCopied(true)
      } catch {
        // Sandboxed or insecure contexts: fall back to a transient textarea selection.
        const textArea = document.createElement('textarea')
        textArea.value = currentCode
        document.body.appendChild(textArea)
        textArea.select()
        try {
          if (document.execCommand('copy')) setCopied(true)
        } finally {
          document.body.removeChild(textArea)
        }
      }
    }

    const handleTabChange = (value: string) => {
      const idx = Number(value)
      setActiveTabIdx(idx)
      onTabChange?.(idx)
    }

    const header = (
      <div className="flex min-h-10 items-center justify-between border-b border-(--border-subtle) bg-(--surface-bg) pl-3 pr-1.5">
        <div className="flex min-w-0 items-center gap-3 overflow-x-auto">
          {dots && (
            <div className="flex shrink-0 items-center gap-1.5" aria-hidden="true">
              <span className="size-2 rounded-full bg-(--border-strong)" />
              <span className="size-2 rounded-full bg-(--border-strong)" />
              <span className="size-2 rounded-full bg-(--border-strong)" />
            </div>
          )}
          {!hasTabs && singleFilename && (
            <Text as="span" tone="soft" truncate className="text-eyebrow-sm normal-case leading-normal">{singleFilename}</Text>
          )}
          {hasTabs && (
            <TabsPrimitive.List aria-label="Code samples" className="flex items-center">
              {tabs.map((tab, idx) => (
                <TabsPrimitive.Trigger
                  key={`${tab.label}-${idx}`}
                  value={String(idx)}
                  className={cn(
                    'min-h-10 cursor-pointer select-none border-b-2 border-transparent px-3 text-eyebrow text-(--text-muted)',
                    'transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                    'hover:text-(--text-default) data-[state=active]:border-(--accent-text) data-[state=active]:text-(--text-default)',
                    'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
                  )}
                >
                  {tab.label}
                </TabsPrimitive.Trigger>
              ))}
            </TabsPrimitive.List>
          )}
        </div>
        {copyable && (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={handleCopy}
            aria-label={copied ? `Copied ${currentLabel}` : `Copy ${currentLabel}`}
            className="shrink-0 text-(--text-muted) hover:text-(--text-default)"
          >
            {copied ? <Check className="size-4 text-(--accent-text)" aria-hidden="true" /> : <Copy className="size-4" aria-hidden="true" />}
          </Button>
        )}
      </div>
    )

    const frameClassName = cn(
      'overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-subtle) dark:bg-(--graphite-950)',
      className,
    )

    if (!hasTabs) {
      return (
        <div ref={ref} data-slot="code-block" className={frameClassName} {...props}>
          {header}
          <CodeBody code={singleCode} language={singleLanguage} className={bodyClassName} />
          <Footer footer={singleFooter} />
        </div>
      )
    }

    return (
      <div ref={ref} data-slot="code-block" className={frameClassName} {...props}>
        <TabsPrimitive.Root value={String(activeTabIdx)} onValueChange={handleTabChange}>
          {header}
          {tabs.map((tab, idx) => (
            <TabsPrimitive.Content
              key={`${tab.label}-${idx}`}
              value={String(idx)}
              className="focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <CodeBody code={tab.code} language={tab.language ?? singleLanguage} className={bodyClassName} />
              <Footer footer={tab.footer ?? singleFooter} />
            </TabsPrimitive.Content>
          ))}
        </TabsPrimitive.Root>
      </div>
    )
  },
)

CodeBlock.displayName = 'CodeBlock'
