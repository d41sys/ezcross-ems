'use client'

import type { ComponentProps, ReactNode } from 'react'
import {
  Legend,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'

export interface ComparisonKpiColumn {
  id: string | number
  label: ReactNode
  /** Series token (e.g. `--info-solid`) linking the column to its chart colour. */
  color?: string
}

export interface ComparisonKpiRow {
  key: string
  label: string
  unit?: string
  better: 'higher' | 'lower'
  /** One value per column; `null` = not available (shown as —, never "best"). */
  values: Array<number | null>
  digits?: number
}

interface ComparisonKpiTableProps extends Omit<ComponentProps<typeof Table>, 'children'> {
  columns: ComparisonKpiColumn[]
  rows: ComparisonKpiRow[]
}

function bestIndex(values: Array<number | null>, better: 'higher' | 'lower'): number {
  let best = -1
  values.forEach((value, index) => {
    if (value == null) return
    const current = best >= 0 ? values[best] : null
    if (current == null || (better === 'higher' ? value > current : value < current)) best = index
  })
  return best
}

/** KPI × scenario table: mono figures, best value per row highlighted. */
export function ComparisonKpiTable({ columns, rows, ...props }: ComparisonKpiTableProps) {
  return (
    <Table framed aria-label="KPI comparison" {...props}>
      <TableHeader>
        <TableRow>
          <TableHead>KPI</TableHead>
          {columns.map((column) => (
            <TableHead key={column.id} numeric>
              {column.color ? (
                <Legend items={[{ label: column.label, color: column.color }]} className="justify-end" />
              ) : (
                column.label
              )}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => {
          const best = bestIndex(row.values, row.better)
          return (
            <TableRow key={row.key} data-testid={`kpi-row-${row.key}`}>
              <TableHead scope="row">
                <Text size="sm" weight="medium" className="whitespace-nowrap">
                  {row.label}
                  {row.unit && (
                    <Text as="span" mono size="xs" tone="muted" className="ml-1.5">
                      {row.unit}
                    </Text>
                  )}
                </Text>
              </TableHead>
              {columns.map((column, index) => {
                const isBest = index === best
                return (
                  <TableCell
                    key={column.id}
                    numeric
                    data-best={isBest ? 'true' : 'false'}
                    className={cn(isBest && 'font-semibold text-(--success-foreground)')}
                  >
                    {formatNumber(row.values[index] ?? null, row.digits ?? 1)}
                  </TableCell>
                )
              })}
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}
