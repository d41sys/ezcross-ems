// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/ToolView.tsx (MIT, © Mario Zechner / Stencil Labs)
'use client'

import { useId, useState, type ReactNode } from 'react'
import { z } from 'zod'
import { Badge, Button, Collapse, Text } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { formatDuration } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import { AgentChevron, AgentStatusGlyph } from '../agent-primitives'
import {
  outcomeChip,
  partialTail,
  toolDuration,
  toolOutcome,
  toolStatus,
  toolStatusLabel,
  toolTone,
} from './outcome'
import { resolveToolRenderer } from './registry'
import type { ToolRenderHost, ToolRenderProps, ToolResultLike } from './types'

const ArgsSchema = z.record(z.string(), z.unknown())

export interface ToolViewProps {
  name: string
  /** Raw tool-call arguments (untrusted JSON). */
  args?: unknown
  result?: ToolResultLike
  /** Tool is executing (live `activeTools` entry). */
  running?: boolean
  /** Latest `tool_execution_update` payload; its tail shows under the row while running. */
  partialResult?: unknown
  /** Model-provided intent, shown atop the body and as the row tooltip. */
  intent?: string
  defaultOpen?: boolean
  host?: ToolRenderHost
}

/**
 * Stack of tool rows; one hover box glides between the rows (rows paint no
 * hover background of their own).
 */
export function ToolCallList({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div role="group" aria-label="Tool calls" className={cn('relative isolate flex flex-col', className)}>
      <SlidingHighlight items="[data-tool-row]" className="rounded-md bg-(--surface-hover)" />
      {children}
    </div>
  )
}

/**
 * Codex tool row: status glyph · mono name · renderer summary · outcome chip ·
 * duration · chevron. Open: intent, then the renderer body. While running the
 * partial output tail streams under the row.
 */
export function ToolView({ name, args: rawArgs, result, running = false, partialResult, intent, defaultOpen = false, host }: ToolViewProps) {
  const [open, setOpen] = useState(defaultOpen)
  const bodyId = useId()
  const parsedArgs = ArgsSchema.safeParse(rawArgs)
  const status = toolStatus(running, result)
  const outcome = toolOutcome(result)
  const chip = outcomeChip(status, outcome)
  const durationS = toolDuration(result)
  const renderer = resolveToolRenderer(name, result)
  const props: ToolRenderProps = {
    name,
    args: parsedArgs.success ? parsedArgs.data : {},
    partialResult,
    result,
    isError: status === 'err',
    status,
    host,
  }
  // Last 5 lines of the 2 kB tail; the box clips from the top if lines wrap.
  const tail = status === 'run' ? partialTail(partialResult).split('\n').slice(-5).join('\n') : ''
  const trimmedIntent = intent?.trim()

  return (
    <div data-slot="tool-view" data-status={status} className="flex flex-col">
      <Button
        type="button"
        variant="bare"
        size="bare"
        data-tool-row=""
        onClick={() => setOpen(prev => !prev)}
        aria-expanded={open}
        aria-controls={bodyId}
        aria-label={`Tool call: ${name} (${toolStatusLabel(status, outcome)})`}
        title={trimmedIntent || undefined}
        className="-mx-1.5 h-8 justify-start gap-2 rounded-md px-1.5 font-normal active:scale-100 focus-visible:ring-offset-0"
      >
        <AgentStatusGlyph tone={toolTone(status, outcome)} />
        <Text as="span" size="xs" mono tone="default" className="shrink-0 whitespace-nowrap">
          {name}
        </Text>
        <span className="flex min-w-0 flex-1 items-center overflow-hidden">
          <renderer.Summary {...props} />
        </span>
        {chip && (
          <Badge shape="pill" size="sm" variant="warning" className="shrink-0" data-slot="tool-outcome">
            {chip}
          </Badge>
        )}
        {typeof durationS === 'number' && (
          <Text as="span" size="xs" mono tone="muted" className="shrink-0 whitespace-nowrap">
            {formatDuration(durationS)}
          </Text>
        )}
        <AgentChevron open={open} />
      </Button>

      <Collapse open={open} id={bodyId} lazy scrollIntoViewOnOpen>
        <div className="flex flex-col gap-2 pb-2 pl-4.5 pt-1">
          {trimmedIntent && (
            <Text variant="caption" tone="soft" leading="relaxed" data-slot="tool-intent">
              {trimmedIntent}
            </Text>
          )}
          {renderer.Body && <renderer.Body {...props} />}
        </div>
      </Collapse>

      {tail && (
        <Text
          as="div"
          size="xs"
          mono
          tone="muted"
          data-slot="tool-partial"
          aria-live="polite"
          className="mb-1 ml-4.5 flex max-h-24 flex-col justify-end overflow-hidden whitespace-pre-wrap break-words border-l border-(--border-subtle) pl-2 leading-relaxed"
        >
          <span>{tail}</span>
        </Text>
      )}
    </div>
  )
}
