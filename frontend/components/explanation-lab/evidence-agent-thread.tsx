'use client'

import { useMemo, useState, type FormEvent } from 'react'
import { Badge, Button, Input, Text } from '@/components/ui'
import type { ExplanationArtifact, ExplanationBlock, ExplanationSelection } from '@/types/explanation-artifact'
import { FORECAST_PROMPTS, OPTIMISATION_PROMPTS, answerQuestion, type EvidenceAnswer } from './evidence-answers'
import { humanize } from './evidence'

interface EvidenceAgentThreadProps {
  selection: ExplanationSelection
  artifact?: ExplanationArtifact
  blocks?: ExplanationBlock[]
}

interface ThreadMessage {
  question: string
  answer: EvidenceAnswer
}

/**
 * Evidence assistant — grounded Q&A over the computed explanation blocks (see `answerQuestion`).
 * Suggested prompts ask the questions the evidence can answer; free text is routed the same way.
 */
export function EvidenceAgentThread({ selection, artifact, blocks = [] }: EvidenceAgentThreadProps) {
  const [messages, setMessages] = useState<ThreadMessage[]>([])
  const [input, setInput] = useState('')
  const byId = useMemo(() => Object.fromEntries(blocks.map(b => [b.block_id, b])), [blocks])
  const prompts = artifact?.workload === 'optimisation' ? OPTIMISATION_PROMPTS : FORECAST_PROMPTS

  const ask = (question: string) => {
    const text = question.trim()
    if (!text) return
    const answer = answerQuestion(text, { workload: artifact?.workload, blocks: byId, cohort: selection.cohort })
    setMessages(prev => [...prev, { question: text, answer }])
    setInput('')
  }

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    ask(input)
  }

  return (
    <div className="flex flex-col gap-3">
      {messages.length > 0 && (
        <div className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto" role="log" aria-label="Assistant answers" aria-live="polite">
          {messages.map((m, i) => (
            <div key={i} className="flex flex-col gap-1.5">
              <div className="ml-6 rounded-md border border-(--border-subtle) px-2.5 py-2">
                <Text size="xs" tone="default" leading="relaxed">{m.question}</Text>
              </div>
              <div className="mr-6 rounded-md bg-(--surface-subtle) px-2.5 py-2">
                <Text size="xs" tone="default" leading="relaxed">{m.answer.content}</Text>
                {m.answer.citations.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {m.answer.citations.map(c => (
                      <Badge key={c} variant="outline" size="xs" mono>{humanize(c)}</Badge>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="flex flex-col gap-1.5">
        <Text variant="eyebrow" size="xs" tone="muted">{messages.length === 0 ? 'Try asking' : 'Ask next'}</Text>
        <div className="flex flex-wrap gap-1.5">
          {prompts.map(p => (
            <Button
              key={p}
              type="button"
              variant="outline"
              size="sm"
              onClick={() => ask(p)}
              className="h-auto min-h-7 px-2.5 py-1 text-left text-xs font-normal whitespace-normal"
            >
              {p}
            </Button>
          ))}
        </div>
      </div>

      <form onSubmit={onSubmit} className="flex gap-2">
        <Input
          type="text"
          value={input}
          onChange={e => setInput(e.target.value)}
          placeholder={artifact?.workload === 'optimisation' ? 'Ask about cost, limits, optimality…' : 'Ask about drivers, accuracy, hours…'}
          aria-label="Ask the evidence assistant"
          className="h-8 flex-1 text-xs"
        />
        <Button type="submit" disabled={!input.trim()} size="sm" className="h-8">
          Ask
        </Button>
      </form>
    </div>
  )
}
