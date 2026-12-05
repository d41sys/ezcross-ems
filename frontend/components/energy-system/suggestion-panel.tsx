'use client'

import { useEffect, useState } from 'react'
import {
  Button,
  CloseWorkbenchIcon,
  ExamplesIdeaIcon,
  PlugWorkbenchIcon,
  SlidingHighlight,
  Stack,
  Text,
  WarningWorkbenchIcon,
} from '@/components/ui'
import type { Suggestion } from '@/lib/spatial-suggestions'

interface SuggestionPanelProps {
  suggestions: Suggestion[]
  onApply: (suggestion: Suggestion) => void
  onDismiss: (suggestionId: string) => void
  closeSignal?: number
}

const EASE_OUT = 'cubic-bezier(0.16, 1, 0.3, 1)'

const SEVERITY_ICON = {
  error: <PlugWorkbenchIcon className="size-3.5 text-(--danger-solid)" aria-hidden="true" />,
  warning: <WarningWorkbenchIcon className="size-3.5 text-(--warning-solid)" aria-hidden="true" />,
  info: <PlugWorkbenchIcon className="size-3.5 text-(--info-solid)" aria-hidden="true" />,
} as const

function SuggestionList({
  suggestions,
  onApply,
  onDismiss,
}: {
  suggestions: Suggestion[]
  onApply: (suggestion: Suggestion) => void
  onDismiss: (suggestionId: string) => void
}) {
  return (
    <div className="relative isolate flex max-h-[240px] flex-col gap-0.5 overflow-y-auto p-2">
      <SlidingHighlight items="[data-suggestion-row]" className="rounded-[7px] bg-(--surface-subtle)" />
      {suggestions.slice(0, 5).map((suggestion) => (
        <Stack
          key={suggestion.id}
          data-suggestion-row=""
          gap={1}
          className="group rounded-[7px] px-2.5 py-2"
        >
          <div className="flex items-start gap-2">
            <div className="mt-0.5 shrink-0">{SEVERITY_ICON[suggestion.severity]}</div>
            <div className="flex min-w-0 flex-1 flex-col gap-0">
              <Text size="xs" className="font-medium">
                {suggestion.title}
              </Text>
              <Text variant="caption" tone="soft">
                {suggestion.description}
              </Text>
            </div>
            {/* Shown on hover or focus; a touch screen has no hover, so it stays visible there. */}
            <Button
              variant="ghost"
              size="icon"
              onClick={() => onDismiss(suggestion.id)}
              className="-mt-0.5 -mr-1 size-6 shrink-0 rounded-[5px] opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100 [&_svg]:size-3"
              aria-label={`Dismiss: ${suggestion.title}`}
            >
              <CloseWorkbenchIcon aria-hidden="true" />
            </Button>
          </div>
          {suggestion.action && (
            <Stack direction="row" align="center" gap={3} className="ml-5">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onApply(suggestion)}
                className="-ml-2 h-6 rounded-[6px] px-2 text-xs font-medium text-(--accent-text) hover:bg-(--interactive-selected-bg)"
              >
                {suggestion.action.label}
              </Button>
            </Stack>
          )}
        </Stack>
      ))}
      {suggestions.length > 5 && (
        <Text variant="caption" className="text-numeric px-2.5 py-1" tone="muted">
          +{suggestions.length - 5} more
        </Text>
      )}
    </div>
  )
}

/** The open suggestions for the site: one button on the canvas that opens the list beside it. */
export function SuggestionPanel({ suggestions, onApply, onDismiss, closeSignal }: SuggestionPanelProps) {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (closeSignal !== undefined) setOpen(false) // eslint-disable-line react-hooks/set-state-in-effect
  }, [closeSignal])

  if (suggestions.length === 0) return null

  const errorCount = suggestions.filter((s) => s.severity === 'error').length
  const warningCount = suggestions.filter((s) => s.severity === 'warning').length

  return (
    <div className="pointer-events-auto flex items-end gap-2">
      <Button
        variant="outline"
        size="sm"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="h-7 gap-1.5 rounded-sm border-(--border-default) bg-(--surface-bg) px-2.5 text-xs whitespace-nowrap aria-expanded:border-(--interactive-selected-border) aria-expanded:bg-(--interactive-selected-bg) aria-expanded:text-(--accent-text) [&_svg]:size-3.5"
      >
        <ExamplesIdeaIcon aria-hidden="true" />
        <span>
          {suggestions.length}
          <span className="max-sm:sr-only"> {suggestions.length === 1 ? 'suggestion' : 'suggestions'}</span>
        </span>
        {(errorCount > 0 || warningCount > 0) && (
          <span aria-hidden="true" className={`size-1.5 rounded-full ${errorCount > 0 ? 'bg-(--danger-solid)' : 'bg-(--warning-solid)'}`} />
        )}
      </Button>

      {/* The list opens to the right of the button, growing from its bottom-left corner. Closed, it is inert: out of the tab order and hidden from screen readers. */}
      <div
        inert={!open}
        className="w-72 origin-bottom-left overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none motion-reduce:transition-none!"
        style={{
          transformOrigin: '0 100%',
          opacity: open ? 1 : 0,
          transform: open ? 'scale(1)' : 'scale(0.96)',
          width: open ? '18rem' : 0,
          pointerEvents: open ? 'auto' : 'none',
          transition: `opacity 200ms ${EASE_OUT}, transform 200ms ${EASE_OUT}, width 200ms ${EASE_OUT}`,
        }}
      >
        <div className="flex items-center justify-between gap-2 border-b border-(--border-subtle) px-3.5 py-2.5">
          <Text size="xs" weight="semibold">
            Suggestions
          </Text>
          <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
            {suggestions.length}
          </span>
        </div>
        <SuggestionList suggestions={suggestions} onApply={onApply} onDismiss={onDismiss} />
      </div>
    </div>
  )
}
