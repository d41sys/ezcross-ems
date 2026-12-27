'use client'

import { useCallback, useState } from 'react'
import { answerLibrary } from './library'
import { BuiltinActionType, Renderer, type ActionEvent, type ParseResult } from '@openuidev/react-lang'
import { CodeBlock } from '@/components/ui'
import { useAgentAsk } from '../agent-provider'

/** Errors of the model are not errors of the page: what could be drawn is drawn. */
const ignoreErrors = () => {}

/** Interface the agent wrote in an answer. While it streams, `source` grows by whole statements. */
export function AnswerUi({ source, streaming }: { source: string; streaming: boolean }) {
  const ask = useAgentAsk()
  const [unreadable, setUnreadable] = useState(false)

  const onAction = useCallback(
    (event: ActionEvent) => {
      if (event.type === BuiltinActionType.ContinueConversation) ask?.(event.humanFriendlyMessage)
    },
    [ask],
  )
  const onParseResult = useCallback((result: ParseResult | null) => setUnreadable(result !== null && result.root === null), [])

  return (
    <div data-slot="answer-ui" className="empty:hidden">
      <Renderer
        library={answerLibrary}
        response={source}
        isStreaming={streaming}
        onAction={onAction}
        onError={ignoreErrors}
        onParseResult={onParseResult}
      />
      {unreadable && !streaming && <CodeBlock code={source} />}
    </div>
  )
}
