'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { Database, Download, Maximize2 } from '@/components/ui/solar-icons'
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { formatDateTime, formatNumber } from '@/lib/formatters'
import { type ForecastDataRow, forecastColumns, formatCell, formatMinutes, resolutionMinutes, toCsv } from './run-data'

const PAGE = 200
const PREVIEW_ROWS = 6
/** Rows `RowsTable` renders at first and adds each time its end scrolls into view. */
const ROWS_BATCH = 100

export interface ForecastDataCardProps {
  rows: ForecastDataRow[]
  /** Base name of the exported CSV file. */
  fileName: string
  className?: string
}

/** Every column of `rows`, row numbers first; the header stays pinned while rows scroll. */
export function RowsTable({
  rows,
  columns,
  framed = false,
  maxHeightClassName,
}: {
  rows: ForecastDataRow[]
  columns: string[]
  framed?: boolean
  maxHeightClassName?: string
}) {
  // Long result sets render in batches: a sentinel after the last row adds the next batch when it is seen.
  const [shown, setShown] = useState(ROWS_BATCH)
  const sentinel = useRef<HTMLTableRowElement>(null)
  const more = shown < rows.length
  useEffect(() => {
    const node = sentinel.current
    if (!more || !node) return
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setShown((n) => n + ROWS_BATCH)
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [more, shown])
  return (
    <Table framed={framed} maxHeightClassName={maxHeightClassName}>
      <TableHeader>
        <TableRow>
          <TableHead numeric className="w-12">#</TableHead>
          {columns.map((column) => (
            <TableHead key={column} numeric={column !== 'timestamp'}>
              {column}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.slice(0, shown).map((row, index) => (
          <TableRow key={`${row.timestamp}-${index}`}>
            <TableCell numeric className="text-(--text-muted)">{index + 1}</TableCell>
            {columns.map((column) => (
              <TableCell
                key={column}
                numeric={column !== 'timestamp'}
                className={column === 'timestamp' ? 'text-numeric whitespace-nowrap' : undefined}
              >
                {column === 'timestamp' ? formatDateTime(String(row[column])) : formatCell(row[column])}
              </TableCell>
            ))}
          </TableRow>
        ))}
        {more && (
          <TableRow ref={sentinel} aria-hidden="true">
            <TableCell colSpan={columns.length + 1} className="text-center text-(--text-muted)">
              Loading more rows… ({formatNumber(shown)} of {formatNumber(rows.length)})
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  )
}

/** The validation result set: summary and first rows inline, every row in a full-size dialog. */
export function ForecastDataCard({ rows, fileName, className }: ForecastDataCardProps) {
  const [visible, setVisible] = useState(PAGE)
  const columns = useMemo(() => forecastColumns(rows), [rows])
  const days = useMemo(() => new Set(rows.map((row) => row.timestamp.slice(0, 10))).size, [rows])
  const first = rows[0]?.timestamp
  const last = rows.at(-1)?.timestamp
  const range = first && last ? `${formatDateTime(first)} → ${formatDateTime(last)}` : '—'
  const shape = `${formatNumber(rows.length)} rows × ${formatNumber(columns.length)} columns · ${formatNumber(days)} day${days === 1 ? '' : 's'} · ${formatMinutes(resolutionMinutes(rows))} step`

  const handleDownload = () => {
    const url = URL.createObjectURL(new Blob([toCsv(rows, columns)], { type: 'text/csv' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${fileName}.csv`
    anchor.click()
    URL.revokeObjectURL(url)
  }

  return (
    <Dialog>
      <Card className={className}>
        <CardHeader
          className="pb-3"
          action={
            <div className="flex items-center gap-1">
              <Button type="button" variant="ghost" size="sm" onClick={handleDownload}>
                <Download aria-hidden="true" />
                CSV
              </Button>
              <DialogTrigger asChild>
                <Button type="button" variant="outline" size="sm">
                  <Maximize2 aria-hidden="true" />
                  View all rows
                </Button>
              </DialogTrigger>
            </div>
          }
        >
          <CardTitle className="flex items-center gap-2">
            <Database className="size-4 text-(--text-soft)" aria-hidden="true" />
            Forecasted data
          </CardTitle>
          <CardDescription>
            {shape} · {range}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-2 px-0 pb-3 [&_td:first-child]:pl-5 [&_th:first-child]:pl-5">
          <RowsTable rows={rows.slice(0, PREVIEW_ROWS)} columns={columns} />
          {rows.length > PREVIEW_ROWS && (
            <Text size="xs" tone="muted" className="px-5">
              First {PREVIEW_ROWS} of {formatNumber(rows.length)} rows
            </Text>
          )}
        </CardContent>
      </Card>

      <DialogContent size="2xl" className="h-[min(88dvh,56rem)]">
        <DialogHeader icon={<Database />}>
          <DialogTitle>Forecasted data</DialogTitle>
          <DialogDescription>
            {shape} · {range}
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="flex flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <Text size="xs" tone="muted">
              Showing {formatNumber(Math.min(visible, rows.length))} of {formatNumber(rows.length)}
            </Text>
            <Button type="button" variant="outline" size="sm" onClick={handleDownload}>
              <Download aria-hidden="true" />
              Download CSV
            </Button>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-3">
            <RowsTable rows={rows.slice(0, visible)} columns={columns} framed maxHeightClassName="max-h-none min-h-0 flex-1" />
            {visible < rows.length && (
              <Button type="button" variant="ghost" size="sm" className="self-center" onClick={() => setVisible((v) => v + PAGE)}>
                Load {formatNumber(Math.min(PAGE, rows.length - visible))} more rows
              </Button>
            )}
          </div>
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
