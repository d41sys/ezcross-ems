'use client'
// Adapted from oh-my-pi collab-web packages/collab-web/src/components/shell/Composer.tsx (MIT, © Mario Zechner / Stencil Labs)

import { useLayoutEffect, useRef } from 'react'
import { ArrowUp, Square } from '@/components/ui/solar-icons'
import { shouldSubmitOnEnter } from '@/lib/agent/composer'
import { Badge, Button, Text, Textarea } from '@/components/ui'
import { AgentContextMeter } from './agent-context-meter'
import { AgentModelPicker } from './agent-model-picker'
import { useAgent } from './agent-provider'

/** Starter prompts: an empty conversation lists them, Home offers them as examples. */
export const AGENT_PROMPT_SUGGESTIONS = [
  'Compare MILP and rule-based dispatch for July',
  'Size a battery for peak shaving at a 630 kW connection',
  'Forecast next week’s PV output for my environment',
]

/**
 * Codex-style composer: one rounded field with an auto-growing prompt, the messages that wait above it, and a
 * footer row that holds what
 * the next answer depends on (model, effort) on the left, and the context meter with Send on the right.
 * Enter sends, Shift+Enter inserts a newline; Enter never sends mid-IME-composition. While the agent
 * works, Enter queues a follow-up (sent after `agent_end`) and Send becomes Stop when the source can abort.
 */
export function AgentComposer() {
  const {
    draft,
    setDraft,
    pending,
    working,
    send,
    queue,
    enqueue,
    removeQueued,
    queuePaused,
    sendNextQueued,
    abort,
    capabilities,
    hasPendingApproval,
  } = useAgent()
  const formRef = useRef<HTMLFormElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // WebKit fires the confirming Enter keydown after `compositionend`; the reset waits a tick.
  const composingRef = useRef(false)

  // Autosize: grow with the content; the CSS max-height caps it at ~8 rows, then it scrolls.
  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [draft])

  const submit = async () => {
    const text = draft
    if (!text.trim()) return
    if (pending || hasPendingApproval) {
      enqueue(text)
      setDraft('')
      return
    }
    setDraft('')
    // A refused send has shown its own error turn; the text comes back.
    const sent = await send(text).catch(() => false)
    if (!sent) setDraft(text)
  }

  const canStop = working && capabilities.abort

  return (
    // 16px outside, 8px controls: 1px frame and 7px of room keep the two curves parallel.
    <div
      data-slot="agent-composer"
      className="shrink-0 rounded-2xl border border-(--border-default) bg-(--surface-bg) p-[7px]"
    >
      {queue.length > 0 && (
        <div role="group" aria-label="Queued messages" className="mb-1.5 flex flex-wrap items-center gap-1.5 px-1">
          <Text as="span" variant="caption">
            {queuePaused ? 'Queue paused' : `${queue.length} queued`}
          </Text>
          {queuePaused && (
            <Button type="button" size="sm" variant="secondary" disabled={pending || hasPendingApproval} onClick={sendNextQueued}>
              Send next
            </Button>
          )}
          {queue.map(item => (
            <Badge
              key={item.id}
              size="sm"
              onRemove={() => removeQueued(item.id)}
              removeLabel={`Remove queued message: ${item.text}`}
              className="max-w-56 [&>span]:truncate"
              title={item.text}
            >
              {item.text}
            </Badge>
          ))}
        </div>
      )}
      <form
        ref={formRef}
        onSubmit={e => {
          e.preventDefault()
          void submit()
        }}
        className="@container flex flex-col gap-1.5"
      >
        <Textarea
          ref={inputRef}
          rows={1}
          value={draft}
          onChange={e => setDraft(e.target.value)}
          onCompositionStart={() => {
            composingRef.current = true
          }}
          onCompositionEnd={() => {
            setTimeout(() => {
              composingRef.current = false
            }, 0)
          }}
          onKeyDown={e => {
            const { key, shiftKey, nativeEvent } = e
            if (shouldSubmitOnEnter({ key, shiftKey, isComposing: nativeEvent.isComposing, keyCode: nativeEvent.keyCode }, composingRef.current)) {
              e.preventDefault()
              formRef.current?.requestSubmit()
            }
          }}
          placeholder="Ask the agent to plan an experiment…"
          aria-label="Agent message input"
          className="max-h-[calc(8lh+1rem)] min-h-8 resize-none overflow-y-auto rounded-none border-0 bg-transparent px-2 pb-0 pt-1 leading-relaxed shadow-none focus-visible:border-0 focus-visible:ring-0"
        />
        <div className="flex items-center gap-1">
          <AgentModelPicker side="top" />
          <div className="flex-1" />
          <AgentContextMeter />
          {canStop ? (
            <Button type="button" size="icon-sm" aria-label="Stop" onClick={() => void abort()} className="shrink-0">
              <Square aria-hidden="true" className="agent-pop size-2.5! fill-current" strokeWidth={0} />
            </Button>
          ) : working || hasPendingApproval ? (
            <Button
              type="submit"
              size="icon-sm"
              variant="secondary"
              disabled
              aria-label="Send message"
              aria-description={hasPendingApproval ? 'Answer the pending approval request first' : 'Waiting for the agent'}
              title={hasPendingApproval ? 'Answer the pending approval request first' : 'Waiting for the agent'}
              className="shrink-0"
            >
              <ArrowUp aria-hidden="true" />
            </Button>
          ) : (
            <Button
              type="submit"
              size="icon-sm"
              variant={draft.trim() ? 'default' : 'secondary'}
              loading={pending}
              disabled={!draft.trim()}
              aria-label="Send message"
              aria-keyshortcuts="Enter"
              title="Enter sends, Shift+Enter starts a new line"
              className="shrink-0"
            >
              {!pending && <ArrowUp aria-hidden="true" className="agent-pop" />}
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}
