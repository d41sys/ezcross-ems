'use client'

import { useCallback, useId, useState } from 'react'
import { answerLibrary } from './library'
import { BuiltinActionType, Renderer, type ActionEvent, type OpenUIError, type ParseResult } from '@openuidev/react-lang'
import { Button, CodeBlock, Collapse, Text } from '@/components/ui'
import { AgentChevron } from '../agent-primitives'
import { useAgentAsk } from '../agent-provider'

/** The agent wrote something the chat has no part for. A missing figure must not go unnoticed. */
function LostParts({ source }: { source: string }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <div data-slot="answer-ui-lost" className="flex flex-col not-first:mt-3">
      <Button
        type="button"
        variant="bare"
        size="bare"
        onClick={() => setOpen(prev => !prev)}
        aria-expanded={open}
        aria-controls={id}
        className="w-fit gap-1 rounded-sm font-normal text-(--text-muted) hover:text-(--text-default) active:scale-100"
      >
        <Text as="span" variant="inherit" size="xs">
          Part of this answer could not be drawn
        </Text>
        <AgentChevron open={open} className="size-3 text-current" />
      </Button>
      <Collapse open={open} id={id} lazy>
        <CodeBlock code={source} filename="What the agent wrote" className="mt-2" />
      </Collapse>
    </div>
  )
}

/** Interface the agent wrote in an answer. While it streams, `source` grows by whole statements. */
export function AnswerUi({ source, streaming }: { source: string; streaming: boolean }) {
  const ask = useAgentAsk()
  const [unreadable, setUnreadable] = useState(false)
  const [lost, setLost] = useState(false)

  const onAction = useCallback(
    (event: ActionEvent) => {
      if (event.type === BuiltinActionType.ContinueConversation) ask?.(event.humanFriendlyMessage)
    },
    [ask],
  )
  const onParseResult = useCallback((result: ParseResult | null) => setUnreadable(result !== null && result.root === null), [])
  // A warning means that everything was drawn all the same.
  const onError = useCallback((errors: OpenUIError[]) => setLost(errors.some(error => error.severity !== 'warning')), [])

  return (
    <div data-slot="answer-ui" className="empty:hidden">
      <Renderer
        library={answerLibrary}
        response={source}
        isStreaming={streaming}
        onAction={onAction}
        onError={onError}
        onParseResult={onParseResult}
      />
      {!streaming && (unreadable ? <CodeBlock code={source} /> : lost && <LostParts source={source} />)}
    </div>
  )
}
