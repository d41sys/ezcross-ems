'use client'

import { memo, useMemo, useState } from 'react'
import Link from 'next/link'
import { Clock3, Copy, Cpu, Eye, FlaskConical, Pencil, Trash2 } from 'lucide-react'
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  TableCell,
  TableRow,
  Text,
} from '@/components/ui'
import { formatDuration } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { Experiment, ServiceType } from '@/lib/api/experiments'

const SERVICE_LABEL: Record<ServiceType, string> = {
  forecasting: 'Forecasting',
  optimisation: 'Optimisation',
}

export interface ExperimentCardProps {
  experiment: Experiment
  onOpen: (id: number) => void
  onEdit: (experiment: Experiment) => void
  onDelete: (id: number) => void
  onDuplicate?: (id: number) => void
  /** `table-row` renders inside `<Table framed>`; default renders a Card. */
  variant?: 'table-row' | 'card'
}

export const ExperimentCard = memo(function ExperimentCard({
  experiment,
  onOpen,
  onEdit,
  onDelete,
  onDuplicate,
  variant,
}: ExperimentCardProps) {
  const date = useMemo(() => {
    const rawDate = new Date(experiment.createdAt)
    return isNaN(rawDate.getTime())
      ? 'Unknown'
      : rawDate.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
  }, [experiment.createdAt])

  const [confirmDelete, setConfirmDelete] = useState(false)
  const iconButtonClass = 'size-8'

  const actionButtons = (
    <div className="flex shrink-0 items-center justify-end gap-0.5">
      <Button
        asChild
        variant="ghost"
        size="icon"
        className={iconButtonClass}
        aria-label={`Open results for ${experiment.name}`}
      >
        <Link
          href={`/experiments/${experiment.id}/results`}
          onClick={() => onOpen(experiment.id)}
          aria-label={`Open results for ${experiment.name}`}
        >
          <Eye className="size-3.5" aria-hidden="true" />
        </Link>
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className={iconButtonClass}
        aria-label="Edit experiment"
        onClick={() => onEdit(experiment)}
      >
        <Pencil className="size-3.5" aria-hidden="true" />
      </Button>
      {onDuplicate && (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className={iconButtonClass}
          aria-label="Duplicate experiment"
          onClick={() => onDuplicate(experiment.id)}
        >
          <Copy className="size-3.5" aria-hidden="true" />
        </Button>
      )}
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className={cn(iconButtonClass, 'text-(--danger-foreground)')}
        aria-label="Delete experiment"
        onClick={() => setConfirmDelete(true)}
      >
        <Trash2 className="size-3.5" aria-hidden="true" />
      </Button>
    </div>
  )

  const confirmDialog = confirmDelete && (
    <ConfirmDialog
      open={confirmDelete}
      onOpenChange={setConfirmDelete}
      title="Delete experiment"
      itemKind="Experiment"
      itemName={experiment.name}
      description="This removes the experiment run and its saved outputs."
      consequence="Results, logs, and comparison data for this experiment will no longer be available."
      onConfirm={() => {
        setConfirmDelete(false)
        onDelete(experiment.id)
      }}
    />
  )

  // 1. Table row variant (used inside <Table framed>)
  if (variant === 'table-row') {
    return (
      <>
        <TableRow>
          <TableCell>
            <div className="flex min-w-0 items-center gap-3">
              <div className="min-w-0 flex-1">
                <Text weight="semibold" truncate className="text-(--text-default)">
                  {experiment.name}
                </Text>
                <Text size="sm" tone="soft" truncate className="mt-0.5">
                  {date} · {experiment.engineName} · <Text as="span" mono>{formatDuration(experiment.durationSec)}</Text>
                </Text>
              </div>
            </div>
          </TableCell>
          <TableCell className="hidden sm:table-cell">
            <Text size="sm" tone="soft">
              {SERVICE_LABEL[experiment.service]}
            </Text>
          </TableCell>
          <TableCell className="hidden sm:table-cell">
            <Badge status={experiment.status} />
          </TableCell>
          <TableCell>{actionButtons}</TableCell>
        </TableRow>
        {confirmDialog}
      </>
    )
  }

  // 2. Card (list view). No surface or hover fill of its own: the list's sliding box shows through.
  return (
    <>
      <Card className="flex min-w-0 items-center gap-3 bg-transparent p-3">
        <div className="flex size-9 shrink-0 items-center justify-center rounded-token-md bg-(--surface-subtle)">
          <FlaskConical className="size-4 text-(--text-soft)" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <Text weight="semibold" size="sm" truncate className="text-(--text-default)">
            {experiment.name}
          </Text>
          <div className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
              <Text size="sm" tone="soft" weight="medium">
                {SERVICE_LABEL[experiment.service]}
              </Text>
              <Text size="sm" tone="muted" aria-hidden="true">·</Text>
              <Text size="sm" tone="soft">{date}</Text>
              <Text size="sm" tone="muted" aria-hidden="true">·</Text>
              <div className="inline-flex items-center gap-1">
                <Cpu className="size-3 text-(--text-muted)" aria-hidden="true" />
                <Text size="sm" tone="soft">{experiment.engineName}</Text>
              </div>
              <Text size="sm" tone="muted" aria-hidden="true">·</Text>
              <div className="inline-flex items-center gap-1">
                <Clock3 className="size-3 text-(--text-muted)" aria-hidden="true" />
                <Text size="sm" tone="soft" mono>{formatDuration(experiment.durationSec)}</Text>
              </div>
              <Text size="sm" tone="muted" aria-hidden="true">·</Text>
              <Text size="sm" tone="soft">{experiment.algorithmIds.length} algorithm{experiment.algorithmIds.length === 1 ? '' : 's'}</Text>
          </div>
        </div>
        <Badge status={experiment.status} size="sm" className="shrink-0" />
        {actionButtons}
      </Card>
      {confirmDialog}
    </>
  )
})
