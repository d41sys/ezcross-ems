'use client'

import { useContext } from 'react'
import { Button } from '@/components/ui'
import { useCopy } from '@/components/ui/internal/use-copy'
import { Check, Copy } from '@/components/ui/solar-icons'
import { ANSWER_UI_FENCE } from '@/lib/agent/heal-markdown'
import { ToolResultsContext } from './answer-ui/tool-results'

const loadAsMarkdown = () => import('./answer-ui/as-markdown')

/** What the reader can do with a finished answer. */
export function AnswerActions({ text }: { text: string }) {
  const results = useContext(ToolResultsContext)
  const { copied, copy } = useCopy()
  const drawn = text.includes(ANSWER_UI_FENCE)
  // Loaded before the click: Safari only lets a page copy right after one.
  const prepare = drawn ? () => void loadAsMarkdown() : undefined
  const label = copied ? 'Copied' : 'Copy answer'

  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      className="-ml-1.5 text-(--text-muted) hover:text-(--text-default)"
      onPointerEnter={prepare}
      onFocus={prepare}
      onClick={async () => copy(drawn ? (await loadAsMarkdown()).answerAsMarkdown(text, results) : text)}
      aria-label={label}
      title={label}
    >
      {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
    </Button>
  )
}
