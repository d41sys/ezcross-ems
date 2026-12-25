'use client'
// Adapted from oh-my-pi collab-web packages/collab-web/src/components/shell/Composer.tsx (MIT, © Mario Zechner / Stencil Labs)

import { useLayoutEffect, useRef } from 'react'
import { ArrowBigUp, ArrowUp, CornerDownLeft, Lightbulb, Square } from '@/components/ui/solar-icons'
import { shouldSubmitOnEnter } from '@/lib/agent/composer'
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Kbd,
  Text,
  Textarea,
} from '@/components/ui'
import { AgentModelPicker } from './agent-model-picker'
import { useAgent } from './agent-provider'

/** Starter prompts: the empty drawer lists them, the composer offers them as examples. */
export const AGENT_PROMPT_SUGGESTIONS = [
  'Compare MILP and rule-based dispatch for July',
  'Size a battery for peak shaving at a 630 kW connection',
  'Forecast next week’s PV output for my environment',
]

/**
 * Codex-style composer: one rounded field with an auto-growing prompt and a
 * footer row — quiet secondary controls on the left (key hints when there is
 * room), the model and a round send button on the right. Enter sends,
 * Shift+Enter inserts a newline; Enter never sends mid-IME-composition.
 * While the agent works, Enter queues a
 * follow-up (sent after `agent_end`) and the send button becomes Stop when the
 * source can abort.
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
    const sent = await send(text)
    if (!sent) setDraft(text)
  }

  const canStop = working && capabilities.abort

  return (
    <div className="shrink-0 px-4 pb-4 pt-2">
      {queue.length > 0 && (
        <div role="group" aria-label="Queued messages" className="mb-2 flex flex-wrap items-center gap-1.5">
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
        className="@container flex flex-col rounded-(--radius-sm) border border-(--border-default) bg-(--surface-bg)"
      >
        <Textarea
          ref={inputRef}
          rows={2}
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
          className="max-h-[calc(8lh+1rem)] min-h-16 resize-none overflow-y-auto rounded-none border-0 bg-transparent px-4 pb-1 pt-3 leading-relaxed shadow-none focus-visible:border-0 focus-visible:ring-0"
        />
        <div className="flex items-center gap-2 pb-2 pl-2 pr-2">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label="Example prompts"
                className="h-7 gap-1.5 px-2.5 text-(--text-muted) [&_svg]:size-3.5"
              >
                <Lightbulb aria-hidden="true" />
                Examples
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" side="top" className="max-w-80">
              {AGENT_PROMPT_SUGGESTIONS.map(suggestion => (
                <DropdownMenuItem
                  key={suggestion}
                  className="whitespace-normal py-1.5 leading-snug"
                  onSelect={() => {
                    setDraft(suggestion)
                    inputRef.current?.focus()
                  }}
                >
                  {suggestion}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>

          <Text as="div" variant="caption" aria-hidden="true" className="hidden items-center gap-1 whitespace-nowrap @lg:flex">
            <Kbd>
              <CornerDownLeft />
            </Kbd>
            send
            <Kbd className="ml-1.5">
              <ArrowBigUp />
              <CornerDownLeft />
            </Kbd>
            new line
          </Text>

          <div className="ml-auto flex min-w-0">
            <AgentModelPicker side="top" className="h-7" />
          </div>

          {canStop ? (
            <Button type="button" size="icon-sm" aria-label="Stop" onClick={() => void abort()} className="shrink-0">
              <Square aria-hidden="true" className="size-2.5! fill-current" strokeWidth={0} />
            </Button>
          ) : working || hasPendingApproval ? (
            <Button
              type="submit"
              size="icon-sm"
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
              loading={pending}
              disabled={!draft.trim()}
              aria-label="Send message"
              aria-keyshortcuts="Enter"
              title="Enter sends, Shift+Enter starts a new line"
              className="shrink-0"
            >
              {!pending && <ArrowUp aria-hidden="true" />}
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}
