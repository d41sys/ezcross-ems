'use client'

import { Button, Text } from '@/components/ui'
import type { AgentRun } from '@/types/agent'
import { cn } from '@/lib/utils'
import { formatTime } from '@/lib/formatters'
import { AgentStatusGlyph, type AgentStatusTone } from './agent-primitives'

interface RunProgressCardProps {
  run: AgentRun
  onCancel?: () => void
}

const STATUS_CONFIG = {
  queued: { tone: 'pending', text: 'text-(--text-muted)', label: 'Queued' },
  running: { tone: 'active', text: 'text-(--accent-text)', label: 'Running' },
  completed: { tone: 'done', text: 'text-(--success-foreground)', label: 'Completed' },
  failed: { tone: 'failed', text: 'text-(--danger-foreground)', label: 'Failed' },
  cancelled: { tone: 'idle', text: 'text-(--text-muted)', label: 'Cancelled' },
} as const satisfies Record<AgentRun['status'], { tone: AgentStatusTone; text: string; label: string }>

const CANCELLING = { tone: 'active', text: 'text-(--text-muted)', label: 'Cancelling…' } as const satisfies {
  tone: AgentStatusTone
  text: string
  label: string
}

/** Codex status line for a run: glyph · run id · status · start time · cancel. */
export function RunProgressCard({ run, onCancel }: RunProgressCardProps) {
  // A running run keeps working until the worker reaches its next checkpoint.
  const cancelling = run.status === 'running' && run.cancellation_requested_at != null
  const config = cancelling ? CANCELLING : STATUS_CONFIG[run.status]
  const cancellable = (run.status === 'queued' || run.status === 'running') && !cancelling && onCancel
  const runningChildren = cancelling || run.status === 'cancelled' ? (run.running_children ?? 0) : 0

  return (
    <div
      role="status"
      aria-label={`Run ${run.id} ${config.label}`}
      className="flex h-10 items-center gap-2.5 rounded-lg border border-(--border-default) bg-(--surface-bg) pl-3 pr-1.5"
    >
      <AgentStatusGlyph tone={config.tone} />
      <Text as="span" variant="body" className="whitespace-nowrap">
        Run <Text as="span" mono>#{run.id}</Text>
      </Text>
      <Text as="span" className={cn('whitespace-nowrap text-eyebrow-sm', config.text)}>
        {config.label}
      </Text>
      {runningChildren > 0 && (
        <Text as="span" size="xs" tone="muted" className="truncate">
          {runningChildren === 1
            ? '1 experiment stops after the current step'
            : `${runningChildren} experiments stop after the current step`}
        </Text>
      )}
      <time dateTime={run.created_at} className="ml-auto">
        <Text as="span" size="xs" mono tone="muted">
          {formatTime(run.created_at)}
        </Text>
      </time>
      {cancellable && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onCancel}
          className="h-7 px-2 text-xs text-(--danger-foreground) hover:bg-(--danger-surface)"
          aria-label="Cancel run"
        >
          Cancel
        </Button>
      )}
    </div>
  )
}
