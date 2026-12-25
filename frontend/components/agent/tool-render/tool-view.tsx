// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/ToolView.tsx (MIT, © Mario Zechner / Stencil Labs)
'use client'

import { useId, useState, type ReactNode } from 'react'
import { z } from 'zod'
import { Badge, Button, CheckWorkbenchIcon, Collapse, Text, SlidingHighlight } from '@/components/ui'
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

/** `list_simulation_runs` → "List simulation runs". */
function toolLabel(name: string): string {
  const words = name.replaceAll(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/**
 * Codex tool row: status · name · renderer summary · outcome chip · duration ·
 * chevron, packed to the left. A call that went well gets a quiet tick; only
 * one that runs, waits or went wrong is coloured. Open: intent, then the renderer body. While running the
 * partial output tail streams under the row.
 */
export function ToolView({ name, args: rawArgs, result, running = false, partialResult, intent, defaultOpen = false, host }: ToolViewProps) {
  const [open, setOpen] = useState(defaultOpen)
  const bodyId = useId()
  const parsedArgs = ArgsSchema.safeParse(rawArgs)
  const status = toolStatus(running, result)
  const outcome = toolOutcome(result)
  const chip = outcomeChip(status, outcome)
  const tone = toolTone(status, outcome)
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
        className="-mx-1.5 h-7 justify-start gap-2 rounded-md px-1.5 font-normal active:scale-100 focus-visible:ring-offset-0"
      >
        <span className="flex size-3.5 shrink-0 items-center justify-center">
          {tone === 'done' ? (
            <CheckWorkbenchIcon aria-hidden="true" className="size-3.5! text-(--text-muted)" />
          ) : (
            <AgentStatusGlyph tone={tone} />
          )}
        </span>
        <Text as="span" size="xs" tone="soft" className="shrink-0 whitespace-nowrap">
          {toolLabel(name)}
        </Text>
        <span className="flex min-w-0 items-center overflow-hidden empty:hidden">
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
        <AgentChevron open={open} className="size-3!" />
      </Button>

      <Collapse open={open} id={bodyId} lazy scrollIntoViewOnOpen>
        <div className="flex flex-col gap-2 pb-2 pl-5.5 pt-1">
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
          className="mb-1 ml-5.5 flex max-h-24 flex-col justify-end overflow-hidden whitespace-pre-wrap break-words border-l border-(--border-subtle) pl-2 leading-relaxed"
        >
          <span>{tail}</span>
        </Text>
      )}
    </div>
  )
}
