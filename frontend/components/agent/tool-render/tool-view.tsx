// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/ToolView.tsx (MIT, © Mario Zechner / Stencil Labs)
'use client'

import { useId, useState, type ReactNode } from 'react'
import { z } from 'zod'
import { Badge, Button, Collapse, Text, SlidingHighlight } from '@/components/ui'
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
import type { ToolRenderHost, ToolRenderProps, ToolResultLike, ToolStatus } from './types'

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

/** What the steps of the EMS harness read as while they run and once they are done. */
const STEP_LABELS: Readonly<Record<string, readonly [running: string, done: string]>> = {
  ask_user: ['Asking you', 'Asked you'],
  list_datasets: ['Looking up datasets', 'Looked up datasets'],
  list_forecast_tasks: ['Looking up forecast tasks', 'Looked up forecast tasks'],
  model_catalog: ['Looking up models', 'Looked up models'],
  get_runs: ['Reading runs', 'Read runs'],
  get_experiment: ['Reading the experiment', 'Read the experiment'],
  list_experiments: ['Looking up experiments', 'Looked up experiments'],
  create_forecast_task: ['Creating a forecast task', 'Created a forecast task'],
  update_forecast_task: ['Changing the forecast task', 'Changed the forecast task'],
  run_forecast: ['Starting a forecast', 'Started a forecast'],
  forecast_pipeline: ['Running the forecast', 'Ran the forecast'],
  start_job: ['Starting a job', 'Started a job'],
  get_job_status: ['Checking the job', 'Checked the job'],
  cancel_job: ['Cancelling the job', 'Cancelled the job'],
  search_papers: ['Searching papers', 'Searched papers'],
  search_eu_law: ['Searching EU law', 'Searched EU law'],
}

/**
 * Stack of tool rows; one hover box glides between the rows (rows paint no
 * hover background of their own).
 */
export function ToolCallList({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div role="group" aria-label="Tool calls" className={cn('relative isolate flex flex-col gap-0.5', className)}>
      <SlidingHighlight items="[data-tool-row]" className="rounded-md bg-(--surface-hover)" />
      {children}
    </div>
  )
}

/**
 * The step in words. A tool without its own, and a step that failed or never finished, reads as its
 * name: `list_simulation_runs` → "List simulation runs".
 */
function toolLabel(name: string, status: ToolStatus): string {
  if (Object.hasOwn(STEP_LABELS, name) && (status === 'ok' || status === 'run')) return STEP_LABELS[name]![status === 'ok' ? 1 : 0]
  const words = name.replaceAll(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/**
 * Codex tool row: status · name · renderer summary · outcome chip · duration ·
 * chevron, packed to the left. While the step runs a light passes through its name and its ring
 * turns; the ring closes into a tick when it is done. Open: intent, then the renderer body. While
 * running the partial output tail streams under the row.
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
        className="group/tool -mx-1.5 h-7 justify-start gap-2 rounded-md px-1.5 font-normal active:scale-100 focus-visible:ring-inset focus-visible:ring-offset-0"
      >
        <AgentStatusGlyph tone={tone} />
        <Text
          as="span"
          size="sm"
          tone="soft"
          className={cn('shrink-0 whitespace-nowrap', status === 'run' && 'agent-shimmer')}
        >
          {toolLabel(name, status)}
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
          <Text as="span" size="xs" tone="muted" className="shrink-0 whitespace-nowrap tabular-nums">
            {formatDuration(durationS)}
          </Text>
        )}
        <AgentChevron
          open={open}
          className={cn(
            'size-3! transition-[transform,opacity]',
            !open && 'opacity-0 group-hover/tool:opacity-100 group-focus-visible/tool:opacity-100 [@media(hover:none)]:opacity-100',
          )}
        />
      </Button>

      <Collapse open={open} id={bodyId} lazy scrollIntoViewOnOpen>
        <div className="flex flex-col gap-2 pb-2 pl-6 pt-1">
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
          className="mb-1 ml-6 flex max-h-24 flex-col justify-end overflow-hidden whitespace-pre-wrap break-words rounded-md bg-(--surface-subtle) px-2 py-1.5 leading-relaxed"
        >
          <span>{tail}</span>
        </Text>
      )}
    </div>
  )
}
