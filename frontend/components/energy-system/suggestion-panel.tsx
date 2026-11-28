'use client'

import { useEffect, useState } from 'react'
import { AlertTriangle, Battery, Building2, Cable, ChevronRight, Lightbulb, Unplug, X, Zap } from 'lucide-react'
import { Button, Text, Stack } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import type { Suggestion } from '@/lib/spatial-suggestions'
import type { StructureSummary } from '@/components/energy-system/structure-summary-badge'

interface SuggestionPanelProps {
  suggestions: Suggestion[]
  summary: StructureSummary
  onApply: (suggestion: Suggestion) => void
  onDismiss: (suggestionId: string) => void
  closeSignal?: number
}

// Floating dock surface: flat surface + hairline border (token-based).
const EASE_OUT = 'cubic-bezier(0.32,0.72,0,1)'
const EASE_SPRING = 'cubic-bezier(0.34, 1.56, 0.64, 1)'
const PANEL_BORDER = '1px solid var(--border-subtle)'
const PANEL_SURFACE = 'var(--surface-bg)'

const SEVERITY_ICON = {
  error: <Unplug size={13} className="text-(--danger-solid)" />,
  warning: <AlertTriangle size={13} className="text-(--warning-solid)" />,
  info: <Cable size={13} className="text-(--info-solid)" />,
} as const

function SummaryStat({ icon: Icon, children }: { icon: typeof Building2; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-1.5">
      <Icon size={14} className="text-(--text-soft)" aria-hidden="true" />
      <Text size="sm" className="text-numeric font-medium">
        {children}
      </Text>
    </div>
  )
}

function Dot() {
  return <Text as="span" tone="soft" className="opacity-40">·</Text>
}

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
            <Button
              variant="ghost"
              size="icon"
              onClick={() => onDismiss(suggestion.id)}
              className="h-4 w-4 shrink-0 rounded-full opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100"
              aria-label="Dismiss"
            >
              <X size={10} />
            </Button>
          </div>
          {suggestion.action && (
            <Stack direction="row" align="center" gap={3} className="ml-5">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onApply(suggestion)}
                className="h-auto rounded px-2 py-0.5 text-sm font-medium text-(--accent-text) hover:bg-(--interactive-selected-bg)"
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

export function SuggestionPanel({ suggestions, summary, onApply, onDismiss, closeSignal }: SuggestionPanelProps) {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (closeSignal !== undefined) setOpen(false) // eslint-disable-line react-hooks/set-state-in-effect
  }, [closeSignal])

  const hasContent = suggestions.length > 0 || summary.buildingCount > 0
  if (!hasContent) return null

  const errorCount = suggestions.filter((s) => s.severity === 'error').length
  const warningCount = suggestions.filter((s) => s.severity === 'warning').length
  const hasSuggestions = suggestions.length > 0

  return (
    <div className="pointer-events-auto flex items-end gap-2">
      {/* Always-visible dock — slim bar with flat monochrome stats. */}
      <div
        className="flex items-center gap-2 rounded-lg px-3.5 py-1.5"
        style={{ background: PANEL_SURFACE, border: PANEL_BORDER }}
        role="status"
        aria-label="Network structure summary"
      >
        <SummaryStat icon={Building2}>{summary.buildingCount}</SummaryStat>
        <Dot />
        <SummaryStat icon={Zap}>
          {summary.lecCount} {summary.lecCount === 1 ? 'LEC' : 'LECs'}
        </SummaryStat>
        <Dot />
        <SummaryStat icon={Battery}>{summary.totalCapacityKw.toFixed(0)} kW</SummaryStat>

        {hasSuggestions && (
          <>
            <Dot />
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setOpen((v) => !v)}
              aria-label="Toggle suggestions"
              aria-pressed={open}
              className="-mr-1.5 flex items-center gap-1.5 rounded-md px-2 py-1 transition-colors duration-150 ease-out hover:bg-(--surface-subtle)"
              style={{ background: open ? 'var(--interactive-selected-bg)' : undefined }}
            >
              <Lightbulb size={13} className="text-(--text-soft)" />
              <Text size="sm" className="text-numeric font-medium">
                {suggestions.length}
              </Text>
              {errorCount > 0 && <div className="h-1.5 w-1.5 rounded-full bg-(--danger-solid)" />}
              {errorCount === 0 && warningCount > 0 && (
                <div className="h-1.5 w-1.5 rounded-full bg-(--warning-solid)" />
              )}
              <ChevronRight
                size={12}
                className="text-(--text-soft) transition-transform duration-200"
                style={{ transform: open ? 'none' : 'rotate(0deg)' }}
              />
            </Button>
          </>
        )}
      </div>

      {/* Suggestions panel — expands to the RIGHT of the dock's insight button,
          growing from its bottom-left corner with a spring. */}
      {hasSuggestions && (
        <div
          aria-hidden={!open}
          className="w-72 origin-bottom-left overflow-hidden rounded-lg shadow-float"
          style={{
            transformOrigin: '0 100%',
            opacity: open ? 1 : 0,
            transform: open ? 'scale(1)' : 'scale(0.85)',
            width: open ? '18rem' : 0,
            pointerEvents: open ? 'auto' : 'none',
            background: PANEL_SURFACE,
            transition: `opacity 260ms ${EASE_OUT}, transform 320ms ${EASE_SPRING}, width 320ms ${EASE_OUT}`,
          }}
        >
          <div className="flex items-center gap-2 px-3 pt-2.5 pb-1.5">
            <Lightbulb size={13} className="text-(--text-soft)" />
            <Text size="sm" className="font-semibold">
              Suggestions
            </Text>
            <Text size="sm" className="text-numeric" tone="soft">
              {suggestions.length}
            </Text>
          </div>
          <SuggestionList suggestions={suggestions} onApply={onApply} onDismiss={onDismiss} />
        </div>
      )}
    </div>
  )
}
