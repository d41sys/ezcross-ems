// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/tools/* (MIT, © Mario Zechner / Stencil Labs)
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui'
import { envelopeData } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import { GenericBody } from '../generic'
import type { ToolRenderProps, ToolRenderer } from '../types'
import {
  DatasetInspectArgsSchema,
  DatasetInspectDataSchema,
  type DatasetColumn,
} from './schemas'

function formatCoverage(val: number | string | undefined): string {
  if (val == null) return '—'
  if (typeof val === 'string') return val
  if (val <= 1) return `${(val * 100).toFixed(1)}%`
  return `${val.toFixed(1)}%`
}

function formatDateRange(
  range: string | [string, string] | { start: string; end: string } | undefined,
  start?: string,
  end?: string,
): string {
  if (start && end) return `${start} → ${end}`
  if (!range) return '—'
  if (typeof range === 'string') return range
  if (Array.isArray(range)) return `${range[0]} → ${range[1]}`
  return `${range.start} → ${range.end}`
}

function DatasetInspectSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = DatasetInspectArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData ? DatasetInspectDataSchema.safeParse(rawData) : null

  const dataset =
    parsedArgs.data.dataset ??
    parsedArgs.data.name ??
    (parsedData?.success ? parsedData.data.dataset ?? parsedData.data.name : undefined) ??
    (parsedArgs.data.dataset_id != null ? `dataset #${parsedArgs.data.dataset_id}` : undefined)

  const rows =
    parsedArgs.data.rows ??
    (parsedData?.success ? parsedData.data.rows ?? parsedData.data.row_count : undefined)

  const resolution =
    parsedArgs.data.resolution ??
    (parsedData?.success ? parsedData.data.resolution ?? parsedData.data.time_resolution : undefined)

  const parts = [
    dataset,
    rows != null ? `${rows.toLocaleString()} rows` : undefined,
    resolution,
  ].filter(Boolean)

  return <SummaryText>{parts.length > 0 ? parts.join(' · ') : 'dataset'}</SummaryText>
}

function DatasetInspectBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = DatasetInspectArgsSchema.safeParse(props.args)
  const rawData = envelopeData(props.result)
  const dataParsed = DatasetInspectDataSchema.safeParse(rawData)

  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const data = dataParsed.data
  const columns: DatasetColumn[] = data.columns ?? []
  const datasetResolution = data.resolution ?? data.time_resolution ?? argsParsed.data.resolution
  const datasetDateRange = formatDateRange(data.date_range, data.start_date, data.end_date)

  if (columns.length === 0) {
    return (
      <Table framed={false}>
        <TableHeader>
          <TableRow>
            <TableHead>Property</TableHead>
            <TableHead numeric>Value</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {(data.rows != null || data.row_count != null) && (
            <TableRow>
              <TableCell className="font-medium">Rows</TableCell>
              <TableCell numeric>{(data.rows ?? data.row_count)?.toLocaleString()}</TableCell>
            </TableRow>
          )}
          {datasetResolution && (
            <TableRow>
              <TableCell className="font-medium">Resolution</TableCell>
              <TableCell numeric>{datasetResolution}</TableCell>
            </TableRow>
          )}
          {datasetDateRange !== '—' && (
            <TableRow>
              <TableCell className="font-medium">Date range</TableCell>
              <TableCell numeric>{datasetDateRange}</TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
    )
  }

  return (
    <Table framed={false}>
      <TableHeader>
        <TableRow>
          <TableHead>Column</TableHead>
          <TableHead numeric>Coverage</TableHead>
          <TableHead>Resolution</TableHead>
          <TableHead>Date range</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {columns.map((col, idx) => {
          const colResolution = col.resolution ?? datasetResolution ?? '—'
          const colDateRange = formatDateRange(col.date_range, col.start_date, col.end_date)
          const resolvedDateRange = colDateRange !== '—' ? colDateRange : datasetDateRange

          return (
            <TableRow key={col.name || idx}>
              <TableCell className="font-medium">
                <span className="flex items-center gap-1.5">
                  <span>{col.name}</span>
                  {col.type && (
                    <span className="text-(--text-muted) font-mono text-xs">({col.type})</span>
                  )}
                </span>
              </TableCell>
              <TableCell numeric>{formatCoverage(col.coverage)}</TableCell>
              <TableCell className="font-mono text-xs">{colResolution}</TableCell>
              <TableCell className="font-mono text-xs">{resolvedDateRange}</TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}

export const datasetInspectRenderer: ToolRenderer = {
  Summary: DatasetInspectSummary,
  Body: DatasetInspectBody,
}
