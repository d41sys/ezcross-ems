// Adapted from oh-my-pi collab-web src/components/agents/{AgentsPanel,AgentDrawer}.tsx (MIT, © Mario Zechner / Stencil Labs)
'use client'

import { useCallback, useContext, useId, useMemo, useState, useSyncExternalStore } from 'react'
import { ArrowLeft, ChevronRight } from 'lucide-react'
import { Alert, Button, Collapse, Text } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { AgentStoreContext } from '@/lib/agent/use-agent-store'
import { formatDateTime, formatDuration } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { AgentEvent } from '@/types/agent'
import type { SpecialistSnapshot, SpecialistStatus } from '@/lib/agent/frames'
import {
  AGENT_MOTION,
  AgentBlock,
  AgentChevron,
  AgentStatusGlyph,
  type AgentStatusTone,
} from './agent-primitives'

export interface AgentsPanelProps {
  /** Explicit list of agent snapshots (omp AgentsPanel model). */
  agents?: readonly SpecialistSnapshot[]
  /** Event stream; whitelisted payload parser folds this into snapshots. */
  events?: AgentEvent[]
  /** Action called when Cancel is clicked while specialists are active. */
  onCancel?: () => void
  /** Start expanded (e.g. while a run is in progress). Defaults to false. */
  defaultExpanded?: boolean
  /** Controlled selected specialist ID for the in-drawer detail view. */
  selectedId?: string | null
  /** Callback fired when a specialist is selected or closed in the detail view. */
  onSelect?: (id: string | null) => void
  /** Initial selected specialist ID when uncontrolled. */
  defaultSelectedId?: string | null
}

const STATUS_TONE: Record<SpecialistStatus, AgentStatusTone> = {
  pending: 'pending',
  running: 'active',
  retrying: 'warning',
  completed: 'done',
  failed: 'failed',
  cancelled: 'idle',
}

const STATUS_TEXT: Record<SpecialistStatus, string> = {
  pending: 'text-(--text-muted)',
  running: 'text-(--accent-text)',
  retrying: 'text-(--warning-foreground)',
  completed: 'text-(--success-foreground)',
  failed: 'text-(--danger-foreground)',
  cancelled: 'text-(--text-muted)',
}

function fmtTokens(n: number | undefined): string | null {
  if (typeof n !== 'number' || !Number.isFinite(n) || n <= 0) return null
  if (n < 1000) return `${n}`
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`
  return `${(n / 1_000_000).toFixed(1)}M`
}

function fmtCost(c: number | undefined): string | null {
  if (typeof c !== 'number' || !Number.isFinite(c) || c <= 0) return null
  return `$${c >= 0.01 ? c.toFixed(2) : c.toFixed(3)}`
}

function computeElapsed(entry: SpecialistSnapshot): string | null {
  if (entry.usage?.durationMs !== undefined && entry.usage.durationMs > 0) {
    return formatDuration(entry.usage.durationMs / 1000)
  }
  if (!entry.startedAt || !entry.finishedAt) return null
  const startMs = typeof entry.startedAt === 'number' ? entry.startedAt : Date.parse(entry.startedAt)
  const finishMs = typeof entry.finishedAt === 'number' ? entry.finishedAt : Date.parse(entry.finishedAt)
  if (!Number.isFinite(startMs) || !Number.isFinite(finishMs)) return null
  const seconds = Math.round((finishMs - startMs) / 1000)
  if (!Number.isFinite(seconds) || seconds < 0) return null
  return formatDuration(seconds)
}

/**
 * Whitelisted specialist event parsing.
 * Extracts only whitelisted payload fields into SpecialistSnapshot objects.
 * Free-form fields such as `reasoning` and prototype-injected properties are safely ignored.
 */
function parseSpecialistEvents(events: readonly AgentEvent[]): SpecialistSnapshot[] {
  const entries = new Map<string, SpecialistSnapshot>()

  for (const ev of events) {
    if (!ev || typeof ev.event_type !== 'string' || !ev.event_type.startsWith('specialist_')) continue
    const status = ev.event_type.replace('specialist_', '') as SpecialistStatus
    if (!Object.hasOwn(STATUS_TONE, status)) continue
    if (!ev.payload || typeof ev.payload !== 'object') continue

    const rawTaskName = typeof ev.payload.task_name === 'string' ? ev.payload.task_name : undefined
    const rawName = typeof ev.payload.name === 'string' ? ev.payload.name : undefined
    const name = rawTaskName ?? rawName ?? 'unknown'
    const id = typeof ev.payload.id === 'string' ? ev.payload.id : name

    let entry = entries.get(id)
    if (!entry) {
      entry = { id, taskName: name, status: 'pending' }
      entries.set(id, entry)
    }
    if (typeof ev.payload.purpose === 'string') entry.purpose = ev.payload.purpose
    entry.status = status

    if (status === 'running') {
      if (typeof ev.payload.started_at === 'string' || (typeof ev.payload.started_at === 'number' && Number.isFinite(ev.payload.started_at))) {
        entry.startedAt = ev.payload.started_at
      }
    }
    if (status === 'completed' && typeof ev.payload.summary === 'string') {
      entry.summary = ev.payload.summary
    }
    if (status === 'failed' && typeof ev.payload.error === 'string') {
      entry.error = ev.payload.error
    }
    if (status === 'completed' || status === 'failed') {
      if (typeof ev.payload.finished_at === 'string' || (typeof ev.payload.finished_at === 'number' && Number.isFinite(ev.payload.finished_at))) {
        entry.finishedAt = ev.payload.finished_at
      }
    }
    if (status === 'retrying' && typeof ev.payload.attempt === 'number' && Number.isFinite(ev.payload.attempt)) {
      entry.attempt = ev.payload.attempt
    }

    if (ev.payload.usage && typeof ev.payload.usage === 'object') {
      const u = ev.payload.usage as Record<string, unknown>
      const tokens = typeof u.tokens === 'number' && Number.isFinite(u.tokens) ? u.tokens : undefined
      const cost = typeof u.cost === 'number' && Number.isFinite(u.cost) ? u.cost : undefined
      const durationMs = typeof u.durationMs === 'number' && Number.isFinite(u.durationMs) ? u.durationMs : undefined
      entry.usage = { tokens, cost, durationMs }
    } else {
      const tokens = typeof ev.payload.tokens === 'number' && Number.isFinite(ev.payload.tokens) ? ev.payload.tokens : undefined
      const cost = typeof ev.payload.cost === 'number' && Number.isFinite(ev.payload.cost) ? ev.payload.cost : undefined
      const rawDuration = ev.payload.duration_ms ?? ev.payload.durationMs
      const durationMs = typeof rawDuration === 'number' && Number.isFinite(rawDuration) ? rawDuration : undefined
      if (tokens !== undefined || cost !== undefined || durationMs !== undefined) {
        entry.usage = { tokens, cost, durationMs }
      }
    }
  }

  return Array.from(entries.values())
}

/** Flat full-height header action: same hover for the toggle and Cancel, no press scale. */
const HEADER_ACTION =
  'h-full rounded-none font-normal hover:bg-(--surface-hover) active:scale-100 focus-visible:ring-inset focus-visible:ring-offset-0'

/**
 * Reshaped specialists panel following omp's AgentsPanel model.
 * Renders specialist list rows with status glyph, name, summary, elapsed time,
 * and clicking a row opens an in-drawer detail view with that specialist's events/summary
 * and a back button.
 */
export function AgentsPanel({
  agents,
  events,
  onCancel,
  defaultExpanded = false,
  selectedId: controlledSelectedId,
  onSelect,
  defaultSelectedId = null,
}: AgentsPanelProps) {
  const [expanded, setExpanded] = useState(defaultExpanded)
  const [internalSelectedId, setInternalSelectedId] = useState<string | null>(defaultSelectedId)
  const listId = useId()

  const store = useContext(AgentStoreContext)
  const storeSpecialists = useSyncExternalStore(
    store ? store.subscribe : () => () => {},
    store ? () => store.getSnapshot().specialists : () => null,
  )

  const entries: readonly SpecialistSnapshot[] = useMemo(() => {
    if (agents) return agents
    if (events) return parseSpecialistEvents(events)
    if (storeSpecialists) return storeSpecialists
    return []
  }, [agents, events, storeSpecialists])

  const selectedId = controlledSelectedId !== undefined ? controlledSelectedId : internalSelectedId

  const handleSelect = useCallback(
    (id: string | null) => {
      if (controlledSelectedId === undefined) {
        setInternalSelectedId(id)
      }
      onSelect?.(id)
    },
    [controlledSelectedId, onSelect],
  )

  if (entries.length === 0) return null

  const completed = entries.filter(e => e.status === 'completed').length
  const total = entries.length
  const active = entries.some(e => e.status === 'running' || e.status === 'retrying' || e.status === 'pending')

  const selectedEntry = selectedId ? entries.find(e => e.id === selectedId || e.taskName === selectedId) : null
  const selectedEvents =
    selectedEntry && events
      ? events.filter(
          ev =>
            ev.payload &&
            typeof ev.payload === 'object' &&
            ((ev.payload as Record<string, unknown>).task_name === selectedEntry.taskName ||
              (ev.payload as Record<string, unknown>).id === selectedEntry.id),
        )
      : []

  return (
    <AgentBlock
      title="Specialist activity"
      header={
        <div className="flex h-10 items-stretch">
          <Button
            type="button"
            variant="bare"
            size="bare"
            onClick={() => setExpanded(prev => !prev)}
            className={cn(HEADER_ACTION, 'min-w-0 flex-1 justify-start gap-2 px-3')}
            aria-expanded={expanded}
            aria-controls={listId}
            aria-label={`Specialist activity: ${completed}/${total} completed`}
          >
            <AgentChevron open={expanded} />
            <AgentStatusGlyph tone={active ? 'active' : entries.some(e => e.status === 'failed') ? 'failed' : 'done'} />
            <Text as="span" variant="eyebrow">
              Specialist activity
            </Text>
            <Text as="span" variant="caption" className="ml-auto whitespace-nowrap">
              <Text as="span" mono tone="default">
                {completed}/{total}
              </Text>{' '}
              completed
            </Text>
          </Button>
          {active && onCancel && (
            <Button
              type="button"
              variant="bare"
              size="bare"
              onClick={onCancel}
              className={cn(HEADER_ACTION, 'shrink-0 border-l border-(--border-subtle) px-3 text-xs text-(--danger-foreground)')}
              aria-label="Cancel all specialists"
            >
              Cancel
            </Button>
          )}
        </div>
      }
    >
      {/* Progress hairline: completed share of all specialists. */}
      <div className="h-px bg-(--border-subtle)" aria-hidden="true">
        <div
          className={cn('h-px bg-(--accent-text) transition-[width]', AGENT_MOTION)}
          style={{ width: `${(completed / total) * 100}%` }}
        />
      </div>

      <Collapse open={expanded} id={listId} lazy scrollIntoViewOnOpen>
        {selectedEntry ? (
          /* In-drawer Detail View */
          <div data-testid="specialist-detail-view" className="flex flex-col gap-3 p-3">
            <div className="flex items-center justify-between gap-2 border-b border-(--border-subtle) pb-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => handleSelect(null)}
                aria-label="Back to specialists"
                className="h-7 gap-1 px-2.5 text-xs text-(--text-soft) hover:text-(--text-default)"
              >
                <ArrowLeft className="size-3.5" aria-hidden="true" />
                Back
              </Button>
              <div className="flex items-center gap-2">
                <AgentStatusGlyph tone={STATUS_TONE[selectedEntry.status]} />
                <Text as="span" size="xs" mono tone="default" truncate>
                  {selectedEntry.taskName}
                </Text>
                <Text
                  as="span"
                  className={cn('whitespace-nowrap text-eyebrow-sm transition-colors', AGENT_MOTION, STATUS_TEXT[selectedEntry.status])}
                >
                  {selectedEntry.status}
                </Text>
              </div>
            </div>

            {(selectedEntry.usage?.tokens !== undefined ||
              selectedEntry.usage?.cost !== undefined ||
              computeElapsed(selectedEntry) !== null ||
              selectedEntry.attempt !== undefined) && (
              <div className="flex flex-wrap items-center gap-4 text-xs">
                {selectedEntry.usage?.tokens !== undefined && (
                  <div className="flex items-center gap-1.5">
                    <Text as="span" size="2xs" mono tone="muted">
                      tok
                    </Text>
                    <Text as="span" size="xs" mono tone="default">
                      {fmtTokens(selectedEntry.usage.tokens)}
                    </Text>
                  </div>
                )}
                {selectedEntry.usage?.cost !== undefined && (
                  <div className="flex items-center gap-1.5">
                    <Text as="span" size="2xs" mono tone="muted">
                      cost
                    </Text>
                    <Text as="span" size="xs" mono tone="default">
                      {fmtCost(selectedEntry.usage.cost)}
                    </Text>
                  </div>
                )}
                {computeElapsed(selectedEntry) && (
                  <div className="flex items-center gap-1.5">
                    <Text as="span" size="2xs" mono tone="muted">
                      time
                    </Text>
                    <Text as="span" size="xs" mono tone="default">
                      {computeElapsed(selectedEntry)}
                    </Text>
                  </div>
                )}
                {selectedEntry.attempt !== undefined && (
                  <div className="flex items-center gap-1.5">
                    <Text as="span" size="2xs" mono tone="muted">
                      attempt
                    </Text>
                    <Text as="span" size="xs" mono tone="default">
                      {selectedEntry.attempt}
                    </Text>
                  </div>
                )}
              </div>
            )}

            <div className="flex flex-col gap-2">
              {selectedEntry.purpose && (
                <div className="flex flex-col gap-0.5">
                  <Text as="span" variant="eyebrow" tone="muted">
                    Purpose
                  </Text>
                  <Text variant="caption" tone="default" leading="relaxed">
                    {selectedEntry.purpose}
                  </Text>
                </div>
              )}

              {selectedEntry.summary && (
                <div className="flex flex-col gap-0.5">
                  <Text as="span" variant="eyebrow" tone="muted">
                    Summary
                  </Text>
                  <Text variant="caption" tone="soft" leading="relaxed">
                    {selectedEntry.summary}
                  </Text>
                </div>
              )}

              {selectedEntry.error && (
                <div className="flex flex-col gap-0.5">
                  <Text as="span" variant="eyebrow" tone="danger">
                    Error
                  </Text>
                  <Alert variant="danger">{selectedEntry.error}</Alert>
                </div>
              )}

              {(selectedEntry.startedAt || selectedEntry.finishedAt) && (
                <div className="flex flex-wrap items-center gap-4 pt-1 text-2xs text-(--text-muted)">
                  {selectedEntry.startedAt && <span>Started: {formatDateTime(selectedEntry.startedAt, 'short')}</span>}
                  {selectedEntry.finishedAt && <span>Finished: {formatDateTime(selectedEntry.finishedAt, 'short')}</span>}
                </div>
              )}

              {selectedEvents.length > 0 && (
                <div className="flex flex-col gap-1.5 pt-2">
                  <Text as="span" variant="eyebrow" tone="muted">
                    Event log ({selectedEvents.length})
                  </Text>
                  <ol className="flex flex-col gap-1 rounded-md bg-(--surface-subtle) p-2 text-2xs">
                    {selectedEvents.map((ev, idx) => {
                      const evStatus = ev.event_type.replace('specialist_', '') as SpecialistStatus
                      return (
                        <li key={idx} className="flex items-center justify-between gap-2 font-mono">
                          <span className="flex items-center gap-1.5">
                            <AgentStatusGlyph tone={STATUS_TONE[evStatus] ?? 'idle'} className="size-2" />
                            <span className={STATUS_TEXT[evStatus] ?? 'text-(--text-muted)'}>{ev.event_type}</span>
                          </span>
                          {ev.payload.summary ? (
                            <span className="max-w-[200px] truncate text-(--text-soft)">{String(ev.payload.summary)}</span>
                          ) : ev.payload.error ? (
                            <span className="max-w-[200px] truncate text-(--danger-foreground)">{String(ev.payload.error)}</span>
                          ) : null}
                        </li>
                      )
                    })}
                  </ol>
                </div>
              )}
            </div>
          </div>
        ) : (
          /* List Mode */
          <div className="relative isolate py-1">
            <SlidingHighlight items="[data-slot=specialist-row]" className="bg-(--surface-hover)" />
            <ol className="flex flex-col">
              {entries.map((entry, index) => {
                const elapsed = computeElapsed(entry)
                return (
                  <li
                    key={entry.id || entry.taskName}
                    className="relative flex items-stretch motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-top-1 motion-safe:duration-200"
                  >
                    {/* Rail connecting consecutive steps */}
                    {index < entries.length - 1 && (
                      <span
                        aria-hidden="true"
                        className="pointer-events-none absolute bottom-0 left-[16px] top-[26px] z-10 w-px bg-(--border-subtle)"
                      />
                    )}
                    <Button
                      type="button"
                      variant="bare"
                      size="bare"
                      data-slot="specialist-row"
                      onClick={() => handleSelect(entry.id || entry.taskName)}
                      className="group relative flex w-full items-start gap-3 px-3 py-2 text-left font-normal hover:bg-transparent"
                      aria-label={`View details for ${entry.taskName}: ${entry.status}`}
                    >
                      <AgentStatusGlyph tone={STATUS_TONE[entry.status]} className="mt-1 shrink-0" />
                      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <div className="flex items-baseline gap-2">
                          <Text as="span" size="xs" mono tone="default" truncate>
                            {entry.taskName}
                          </Text>
                          <Text
                            as="span"
                            className={cn('whitespace-nowrap text-eyebrow-sm transition-colors', AGENT_MOTION, STATUS_TEXT[entry.status])}
                          >
                            {entry.status}
                          </Text>
                          {entry.status === 'retrying' && entry.attempt !== undefined && (
                            <Text as="span" size="xs" mono tone="muted">
                              attempt {entry.attempt}
                            </Text>
                          )}
                          {elapsed && (
                            <Text as="span" size="xs" mono tone="muted" className="ml-auto">
                              {elapsed}
                            </Text>
                          )}
                        </div>
                        {entry.purpose && (
                          <Text variant="caption" tone="muted" leading="relaxed" truncate>
                            {entry.purpose}
                          </Text>
                        )}
                        {entry.summary && (
                          <Text variant="caption" tone="soft" leading="relaxed" truncate>
                            {entry.summary}
                          </Text>
                        )}
                        {entry.error && (
                          <Text variant="caption" tone="danger" leading="relaxed" truncate>
                            {entry.error}
                          </Text>
                        )}
                      </div>
                      <ChevronRight
                        className="mt-1 size-3.5 shrink-0 text-(--text-muted) opacity-0 transition-opacity group-hover:opacity-100"
                        aria-hidden="true"
                      />
                    </Button>
                  </li>
                )
              })}
            </ol>
          </div>
        )}
      </Collapse>
    </AgentBlock>
  )
}
