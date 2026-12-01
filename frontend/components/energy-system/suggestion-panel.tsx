'use client'

import { useEffect, useState } from 'react'
import { AlertTriangle, Cable, Lightbulb, Unplug, X } from 'lucide-react'
import { Button, Text, Stack } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import type { Suggestion } from '@/lib/spatial-suggestions'

interface SuggestionPanelProps {
  suggestions: Suggestion[]
  onApply: (suggestion: Suggestion) => void
  onDismiss: (suggestionId: string) => void
  closeSignal?: number
}

const EASE_OUT = 'cubic-bezier(0.32,0.72,0,1)'

const SEVERITY_ICON = {
  error: <Unplug size={13} className="text-(--danger-solid)" />,
  warning: <AlertTriangle size={13} className="text-(--warning-solid)" />,
  info: <Cable size={13} className="text-(--info-solid)" />,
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
    <div className="relative isolate flex flex-col gap-0 max-h-[240px] overflow-y-auto p-1.5 pt-0">
      <SlidingHighlight items="[data-suggestion-row]" className="rounded-[10px] bg-(--surface-subtle)" />
      {suggestions.slice(0, 5).map((suggestion) => (
        <Stack
          key={suggestion.id}
          data-suggestion-row=""
          gap={1}
          className="group rounded-[10px] px-2.5 py-2"
        >
          <div className="flex items-start gap-2">
            <div className="mt-0.5 shrink-0">{SEVERITY_ICON[suggestion.severity]}</div>
            <div className="flex flex-col gap-0 min-w-0 flex-1">
              <Text size="sm" className="font-medium">
                {suggestion.title}
              </Text>
              <Text size="sm" tone="soft">
                {suggestion.description}
              </Text>
            </div>
            {/* Shown on hover or focus; a touch screen has no hover, so it stays visible there. */}
            <Button
              variant="ghost"
              size="icon"
              onClick={() => onDismiss(suggestion.id)}
              className="-mt-1 -mr-1.5 shrink-0 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
              aria-label={`Dismiss: ${suggestion.title}`}
            >
              <X aria-hidden="true" />
            </Button>
          </div>
          {suggestion.action && (
            <Stack direction="row" align="center" gap={3} className="ml-5">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onApply(suggestion)}
                className="-ml-2.5 font-medium text-(--accent-text) hover:bg-(--interactive-selected-bg)"
              >
                {suggestion.action.label}
              </Button>
            </Stack>
          )}
        </Stack>
      ))}
      {suggestions.length > 5 && (
        <Text size="sm" className="text-numeric px-2.5 py-1.5" tone="soft">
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
        className="bg-(--surface-bg) whitespace-nowrap aria-expanded:border-(--brand-primary) aria-expanded:bg-[color-mix(in_oklab,var(--brand-primary)_12%,var(--surface-bg))]"
      >
        <Lightbulb aria-hidden="true" />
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
        className="w-72 origin-bottom-left overflow-hidden rounded-lg bg-(--surface-bg) shadow-float motion-reduce:transition-none!"
        style={{
          transformOrigin: '0 100%',
          opacity: open ? 1 : 0,
          transform: open ? 'scale(1)' : 'scale(0.96)',
          width: open ? '18rem' : 0,
          pointerEvents: open ? 'auto' : 'none',
          transition: `opacity 200ms ${EASE_OUT}, transform 200ms ${EASE_OUT}, width 200ms ${EASE_OUT}`,
        }}
      >
        <div className="flex items-center gap-2 px-3 pt-2.5 pb-1.5">
          <Text size="sm" className="font-semibold">
            Suggestions
          </Text>
          <Text size="sm" className="text-numeric" tone="soft">
            {suggestions.length}
          </Text>
        </div>
        <SuggestionList suggestions={suggestions} onApply={onApply} onDismiss={onDismiss} />
      </div>
    </div>
  )
}
