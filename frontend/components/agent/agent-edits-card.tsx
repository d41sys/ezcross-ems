'use client'

import { Redo2, Undo2 } from 'lucide-react'
import { Alert, Badge, Button, Text } from '@/components/ui'
import {
  latestRedoableEdit,
  latestUndoableEdit,
  type AgentEditHistory,
} from '@/lib/agent/edit-history'
import { cn } from '@/lib/utils'

export interface AgentEditsCardProps {
  edits: AgentEditHistory
  pendingEditId: string | null
  error: string | null
  /** True while a pending approval gate blocks conflicting workbench mutations. */
  blocked?: boolean
  /** False when no workbench undo callback is wired; disables Undo controls cleanly. */
  undoAvailable?: boolean
  /** False when no workbench redo callback is wired; disables Redo controls cleanly. */
  redoAvailable?: boolean
  onUndo: (id: string) => Promise<boolean> | void
  onRedo: (id: string) => Promise<boolean> | void
  onClearError?: () => void
  className?: string
}

/**
 * Compact, reversible agent-edits list rendered inside the agent panel.
 * Displays applied and undone edits newest-first (LIFO stack order) with
 * one-click Undo / Redo controls that behave like native user edits.
 */
export function AgentEditsCard({
  edits,
  pendingEditId,
  error,
  blocked = false,
  undoAvailable = true,
  redoAvailable = true,
  onUndo,
  onRedo,
  onClearError,
  className,
}: AgentEditsCardProps) {
  if (edits.length === 0 && !error) return null

  const appliedCount = edits.filter(edit => !edit.undone).length
  const latestUndoable = latestUndoableEdit(edits)
  const latestRedoable = latestRedoableEdit(edits)
  const orderedEdits = [...edits].reverse()
  const busy = pendingEditId !== null

  return (
    <section
      data-slot="agent-edits"
      aria-label="Agent edits"
      className={cn(
        'overflow-hidden rounded-[12px] border border-(--border-default) bg-(--surface-bg)',
        className,
      )}
    >
      <header className="flex h-9 items-center gap-2 border-b border-(--border-subtle) px-3">
        <Text as="h3" variant="eyebrow" className="whitespace-nowrap">
          Agent edits
        </Text>
        <Badge
          size="sm"
          variant={appliedCount > 0 ? 'brand' : 'neutral'}
          className="ml-auto tabular-nums"
        >
          {appliedCount > 0 ? `${appliedCount} applied` : 'All undone'}
        </Badge>
      </header>

      {error && (
        <div className="border-b border-(--border-subtle) px-3 py-2">
          <Alert
            variant="danger"
            size="compact"
            dismissible={Boolean(onClearError)}
            onDismiss={onClearError}
          >
            {error}
          </Alert>
        </div>
      )}

      {orderedEdits.length > 0 && (
        <ul
          aria-label="Applied agent edits"
          className="max-h-40 divide-y divide-(--border-subtle) overflow-y-auto"
        >
          {orderedEdits.map(record => {
            const isRowBusy = pendingEditId === record.id
            const canUndo = undoAvailable && !record.undone && latestUndoable?.id === record.id && !busy && !blocked
            const canRedo = redoAvailable && record.undone && latestRedoable?.id === record.id && !busy && !blocked
            const disabledReason = blocked
              ? 'Answer the pending approval request first'
              : record.undone
                ? !redoAvailable
                  ? 'Redo is not connected for this view'
                  : latestRedoable?.id !== record.id
                    ? 'Redo more recently undone edits first'
                    : undefined
                : !undoAvailable
                  ? 'Undo is not connected for this view'
                  : latestUndoable?.id !== record.id
                    ? 'Undo newer edits first'
                    : undefined

            return (
              <li
                key={record.id}
                data-slot="agent-edit-row"
                data-undone={record.undone ? 'true' : 'false'}
                className="flex items-center gap-2 px-3 py-2"
              >
                <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <Text
                      as="span"
                      variant="body"
                      weight="medium"
                      truncate
                      className={cn(record.undone && 'text-(--text-muted) line-through')}
                    >
                      {record.target}
                    </Text>
                    <Badge
                      size="xs"
                      variant={record.undone ? 'neutral' : 'success'}
                      className="shrink-0"
                    >
                      {record.undone ? 'Undone' : 'Applied'}
                    </Badge>
                  </div>
                  <Text as="span" variant="caption" tone="muted" truncate>
                    {record.label}
                  </Text>
                </div>

                {record.undone ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    loading={isRowBusy}
                    disabled={!canRedo}
                    title={disabledReason}
                    aria-label={`Redo ${record.target}`}
                    onClick={() => void onRedo(record.id)}
                    className="shrink-0 gap-1"
                  >
                    {!isRowBusy && <Redo2 className="size-3.5" aria-hidden="true" />}
                    Redo
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    loading={isRowBusy}
                    disabled={!canUndo}
                    title={disabledReason}
                    aria-label={`Undo ${record.target}`}
                    onClick={() => void onUndo(record.id)}
                    className="shrink-0 gap-1"
                  >
                    {!isRowBusy && <Undo2 className="size-3.5" aria-hidden="true" />}
                    Undo
                  </Button>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
