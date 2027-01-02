'use client'

import type { ComponentProps, ReactNode } from 'react'
import {
  Badge,
  Button,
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
  /** Which value is the best one; `null` when none is, as for an input of the run. */
  better: 'higher' | 'lower' | null
  /** One value per column; `null` = not available (shown as —, never "best"). */
  values: Array<number | null>
  digits?: number
}

export interface BaselineDelta {
  absDiff: number
  pctDiff: number | null
  tone: 'success' | 'danger' | 'neutral'
  formatted: string
}

interface ComparisonKpiTableProps extends Omit<ComponentProps<typeof Table>, 'children'> {
  columns: ComparisonKpiColumn[]
  rows: ComparisonKpiRow[]
  /** Column index pinned as the named reference baseline. */
  baselineColumnIndex?: number
  /** Callback to promote a non-baseline column to the active baseline. */
  onSelectBaseline?: (columnIndex: number) => void
}

const EPSILON = 1e-9

/**
 * Pure helper computing signed delta vs a reference baseline.
 * Uses percentage points (`pp`) when `unit === '%'` so planners never confuse
 * percentage-of-a-percentage; otherwise formats signed absolute + relative `%`
 * (omitting relative `%` when `baseline` is zero).
 */
export function computeBaselineDelta(
  value: number | null,
  baseline: number | null,
  better: 'higher' | 'lower' | null,
  unit?: string,
  digits: number = 1,
): BaselineDelta | null {
  if (
    value == null ||
    baseline == null ||
    !Number.isFinite(value) ||
    !Number.isFinite(baseline)
  ) {
    return null
  }

  const absDiff = value - baseline
  const hasNonZeroBaseline = Math.abs(baseline) > EPSILON

  if (Math.abs(absDiff) < EPSILON) {
    return {
      absDiff: 0,
      pctDiff: hasNonZeroBaseline ? 0 : null,
      tone: 'neutral',
      formatted: '0',
    }
  }

  const pctDiff = hasNonZeroBaseline ? (absDiff / Math.abs(baseline)) * 100 : null
  const improved = better === 'higher' ? absDiff > 0 : absDiff < 0
  const tone = better === null ? 'neutral' : improved ? 'success' : 'danger'
  const sign = absDiff > 0 ? '+' : '−'
  const absFormatted = formatNumber(Math.abs(absDiff), digits)

  if (unit === '%') {
    return {
      absDiff,
      pctDiff,
      tone,
      formatted: `${sign}${absFormatted} pp`,
    }
  }

  if (pctDiff != null && Number.isFinite(pctDiff)) {
    const pctSign = pctDiff > 0 ? '+' : '−'
    const pctFormatted = formatNumber(Math.abs(pctDiff), 1)
    return {
      absDiff,
      pctDiff,
      tone,
      formatted: `${sign}${absFormatted} (${pctSign}${pctFormatted}%)`,
    }
  }

  return {
    absDiff,
    pctDiff: null,
    tone,
    formatted: `${sign}${absFormatted}`,
  }
}

function bestValue(values: Array<number | null>, better: ComparisonKpiRow['better']): number | null {
  const known = values.filter((value) => value !== null)
  if (better === null || known.length === 0) return null
  return better === 'higher' ? Math.max(...known) : Math.min(...known)
}

/** KPI × scenario table: mono figures, best value per row highlighted, optional baseline deltas. */
export function ComparisonKpiTable({
  columns,
  rows,
  baselineColumnIndex,
  onSelectBaseline,
  ...props
}: ComparisonKpiTableProps) {
  const validBaselineIndex =
    baselineColumnIndex != null &&
    Number.isInteger(baselineColumnIndex) &&
    baselineColumnIndex >= 0 &&
    baselineColumnIndex < columns.length
      ? baselineColumnIndex
      : null

  return (
    <Table framed aria-label="KPI comparison" {...props}>
      <TableHeader>
        <TableRow>
          <TableHead>KPI</TableHead>
          {columns.map((column, index) => {
            const isBaseline = validBaselineIndex !== null && index === validBaselineIndex
            const headerLabel = column.color ? (
              <Legend items={[{ label: column.label, color: column.color }]} className="justify-end" />
            ) : (
              column.label
            )

            return (
              <TableHead key={column.id} numeric>
                {validBaselineIndex !== null ? (
                  <div className="flex flex-col items-end gap-1">
                    <div>{headerLabel}</div>
                    {isBaseline ? (
                      <Badge variant="neutral" size="sm">
                        Baseline
                      </Badge>
                    ) : onSelectBaseline ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-5 px-1.5 text-2xs font-normal"
                        onClick={() => onSelectBaseline(index)}
                        aria-label={
                          typeof column.label === 'string'
                            ? `Set baseline: ${column.label}`
                            : 'Set baseline'
                        }
                      >
                        Set baseline
                      </Button>
                    ) : null}
                  </div>
                ) : (
                  headerLabel
                )}
              </TableHead>
            )
          })}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => {
          const best = bestValue(row.values, row.better)
          const baselineValue =
            validBaselineIndex !== null ? (row.values[validBaselineIndex] ?? null) : null
          const digits = row.digits ?? 1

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
                const value = row.values[index] ?? null
                const isBest = value !== null && value === best
                const delta =
                  validBaselineIndex !== null && index !== validBaselineIndex
                    ? computeBaselineDelta(value, baselineValue, row.better, row.unit, digits)
                    : null

                return (
                  <TableCell
                    key={column.id}
                    numeric
                    data-best={isBest ? 'true' : 'false'}
                    className={cn(isBest && 'font-semibold text-(--success-foreground)')}
                  >
                    {formatNumber(value, digits)}
                    {delta && (
                      <Text
                        as="div"
                        mono
                        size="xs"
                        tone={
                          delta.tone === 'success'
                            ? 'success'
                            : delta.tone === 'danger'
                              ? 'danger'
                              : 'muted'
                        }
                        data-testid={`kpi-delta-${row.key}-${column.id}`}
                        className="font-normal"
                      >
                        Δ {delta.formatted}
                      </Text>
                    )}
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
