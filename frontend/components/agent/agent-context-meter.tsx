'use client'

import { Button, Popover, PopoverContent, PopoverTrigger, Progress, Text } from '@/components/ui'
import { useAgentStore } from '@/lib/agent/use-agent-store'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'

const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

/** Weft's steps: amber from 75%, red from 90%, where the agent soon drops or sums up the start. */
const LEVELS = {
  roomy: { bar: 'default', ink: 'text-(--text-muted)', ring: 'text-(--text-soft)' },
  filling: { bar: 'warning', ink: 'text-(--warning-foreground)', ring: 'text-(--warning-solid)' },
  nearlyFull: { bar: 'danger', ink: 'text-(--danger-foreground)', ring: 'text-(--danger-solid)' },
} as const

/**
 * Ring that fills with the conversation; it opens the exact count. The numbers are the agent's own,
 * so there is nothing here before its first answer, or from an agent that does not count.
 */
export function AgentContextMeter() {
  const usage = useAgentStore(s => s.contextUsage)
  if (!usage) return null

  const percent = Math.min(100, Math.round((usage.tokens / usage.contextWindow) * 100))
  const level = percent >= 90 ? 'nearlyFull' : percent >= 75 ? 'filling' : 'roomy'
  const { bar, ink, ring } = LEVELS[level]

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={`Context: ${percent}% used`}
          title="Context used by this conversation"
          className={cn(
            'shrink-0 gap-1.5 px-1.5 font-normal tabular-nums data-[state=open]:bg-(--interactive-ghost-hover)',
            ink,
          )}
        >
          <svg viewBox="0 0 16 16" fill="none" strokeWidth="2" aria-hidden="true" className="-rotate-90">
            <circle cx="8" cy="8" r="6" stroke="var(--border-strong)" />
            <circle
              cx="8"
              cy="8"
              r="6"
              pathLength="100"
              stroke="currentColor"
              strokeDasharray={`${percent} 100`}
              className={ring}
            />
          </svg>
          <span className="hidden @sm:inline">{`${compact.format(usage.tokens)} / ${compact.format(usage.contextWindow)}`}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" sideOffset={8} className="flex w-60 flex-col gap-2 p-3">
        <Progress value={percent} label="Context" size="sm" variant={bar} />
        <Text as="p" variant="small" className="tabular-nums">
          {`${formatNumber(usage.tokens)} of ${formatNumber(usage.contextWindow)} tokens`}
        </Text>
        <Text as="p" variant="caption" leading="relaxed">
          {level !== 'roomy'
            ? 'Filling up. A new conversation starts empty.'
            : 'The share of the model’s working memory this conversation takes up.'}
        </Text>
      </PopoverContent>
    </Popover>
  )
}
