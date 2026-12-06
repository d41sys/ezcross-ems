'use client'

import { useEffect, useState, type ChangeEvent } from 'react'
import { FileSpreadsheet } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Field,
  FieldLabel,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  Textarea,
  ToggleGroup,
  ToggleGroupItem,
  type BadgeVariant,
} from '@/components/ui'
import {
  getDatasetPreview,
  type Dataset,
  type DatasetCategory,
  type DatasetPreview,
} from '@/lib/api/datasets'
import { cn, formatBytes } from '@/lib/utils'
import { formatDate, formatDateTime, formatNumber } from '@/lib/formatters'
import { useFocusTrap } from '@/hooks/use-focus-trap'

export interface DatasetGridEditorProps {
  dataset: Dataset
  token: string
  onClose: () => void
  onSaved?: () => void
  onSave?: (
    id: number,
    patch: { name: string; category: DatasetCategory; description: string | null },
  ) => Promise<void> | void
  /** Overrides the default global `/datasets/{id}/preview` fetch (e.g. workspace library). */
  loadPreview?: (id: number, rows: number) => Promise<DatasetPreview>
  /** Hides the metadata editing panel when the source has no update endpoint. */
  readOnly?: boolean
}

const CATEGORIES: DatasetCategory[] = ['DEMAND', 'PV', 'WEATHER', 'TARIFF', 'OTHER']

const CATEGORY_LABEL: Record<DatasetCategory, string> = {
  DEMAND: 'Demand',
  PV: 'PV',
  WEATHER: 'Weather',
  TARIFF: 'Tariff',
  OTHER: 'Other',
}

const CATEGORY_BADGE: Record<DatasetCategory, BadgeVariant> = {
  DEMAND: 'brand',
  PV: 'warning',
  WEATHER: 'info',
  TARIFF: 'success',
  OTHER: 'neutral',
}

const ROW_LIMIT_OPTIONS = [100, 500, 1000, 5000] as const
type RowLimit = (typeof ROW_LIMIT_OPTIONS)[number]

export function DatasetGridEditor({
  dataset,
  token,
  onClose,
  onSaved,
  onSave,
  loadPreview,
  readOnly = false,
}: DatasetGridEditorProps) {
  // Metadata state
  const [name, setName] = useState(dataset.name)
  const [category, setCategory] = useState<DatasetCategory>(dataset.category)
  const [description, setDescription] = useState(dataset.description ?? '')
  const [nameError, setNameError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [savedFeedback, setSavedFeedback] = useState(false)

  // Preview state
  const [columns, setColumns] = useState<string[]>([])
  const [rows, setRows] = useState<Record<string, string>[]>([])
  const [totalRows, setTotalRows] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [rowLimit, setRowLimit] = useState<RowLimit>(100)

  const focusTrapRef = useFocusTrap(true)

  const requestKey = `${dataset.id}:${rowLimit}`
  const [prevRequestKey, setPrevRequestKey] = useState(requestKey)
  if (prevRequestKey !== requestKey) {
    setPrevRequestKey(requestKey)
    setLoading(true)
    setError(null)
  }

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const preview = loadPreview
          ? await loadPreview(dataset.id, rowLimit)
          : await getDatasetPreview(dataset.id, token, rowLimit)
        if (cancelled) return
        setColumns(preview.columns)
        setRows(preview.rows)
        setTotalRows(preview.total_rows)
        setLoading(false)
      } catch {
        if (cancelled) return
        setError('Failed to load dataset preview.')
        setLoading(false)
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [dataset.id, token, rowLimit, loadPreview])

  const dirty =
    name !== dataset.name ||
    category !== dataset.category ||
    description !== (dataset.description ?? '')

  async function handleSave() {
    if (!name.trim()) {
      setNameError('Name is required')
      return
    }
    setNameError(null)
    setSaving(true)
    try {
      if (onSave) {
        await onSave(dataset.id, {
          name: name.trim(),
          category,
          description: description.trim() || null,
        })
      }
      setSavedFeedback(true)
      onSaved?.()
      setTimeout(() => setSavedFeedback(false), 3000)
    } finally {
      setSaving(false)
    }
  }

  const facts = datasetFacts(dataset, {
    rows: totalRows ?? dataset.row_count,
    columns: columns.length || dataset.metadata_?.columns?.length || null,
  })

  return (
    <Dialog open onOpenChange={(isOpen) => { if (!isOpen) onClose() }}>
      <DialogContent
        ref={focusTrapRef}
        size="2xl"
        className="h-[calc(100dvh-2.5rem)] max-h-[880px] flex-col gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <DialogHeader className="shrink-0 gap-1.5 border-b border-(--border-subtle) p-6">
          <Text variant="eyebrow" tone="muted">
            Dataset
          </Text>
          <DialogTitle className="text-xl leading-snug">{name || dataset.name}</DialogTitle>
          <Stack direction="row" align="center" gap={2}>
            <Badge variant={CATEGORY_BADGE[category] ?? 'neutral'} size="sm">
              {CATEGORY_LABEL[category]}
            </Badge>
            <Text mono variant="caption" tone="soft">
              {dataset.file_type} · {formatBytes(dataset.file_size_bytes)}
            </Text>
          </Stack>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-8 overflow-y-auto p-6">
          <section
            aria-label="Metadata & settings"
            className={cn(
              'grid gap-6',
              !readOnly && 'lg:grid-cols-[minmax(0,1fr)_15rem] lg:gap-8',
            )}
          >
            {!readOnly && (
              <Stack gap={4}>
                <Text variant="eyebrow" tone="muted">
                  Details
                </Text>
                <div className="grid gap-4 sm:grid-cols-2">
                  <Input
                    id="edit-dataset-name"
                    label="Name"
                    aria-label="Dataset name"
                    value={name}
                    error={nameError ?? undefined}
                    onChange={(e) => {
                      setName(e.target.value)
                      setNameError(null)
                    }}
                    placeholder="Dataset name"
                    className="h-8 rounded-[7px] text-xs"
                  />
                  <Field className="gap-1.5">
                    <FieldLabel htmlFor="edit-dataset-category" className="text-xs font-medium text-(--text-soft)">Category</FieldLabel>
                    <Select value={category} onValueChange={(v) => setCategory(v as DatasetCategory)}>
                      <SelectTrigger
                        id="edit-dataset-category"
                        aria-label="Dataset category"
                        className="h-8 rounded-[7px] px-2.5 text-xs"
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {CATEGORIES.map((c) => (
                          <SelectItem key={c} value={c}>
                            {CATEGORY_LABEL[c]}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </Field>
                  <div className="sm:col-span-2">
                    <Textarea
                      id="edit-dataset-description"
                      label="Description"
                      hint="Optional · shown in the dataset list and library."
                      aria-label="Dataset description"
                      value={description}
                      onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setDescription(e.target.value)}
                      placeholder="What the file contains, where it comes from"
                      rows={3}
                      className="resize-none text-xs"
                    />
                  </div>
                </div>
              </Stack>
            )}

            <Stack
              gap={4}
              className={cn(!readOnly && 'lg:border-l lg:border-(--border-subtle) lg:pl-8')}
            >
              <Text variant="eyebrow" tone="muted">
                File
              </Text>
              <dl
                className={cn(
                  'grid gap-x-6 gap-y-3',
                  readOnly ? 'grid-cols-2 sm:grid-cols-4' : 'grid-cols-2 lg:grid-cols-1',
                )}
              >
                {facts.map((fact) => (
                  <div key={fact.label} className="flex min-w-0 flex-col gap-0.5">
                    <Text as="dt" size="xs" tone="muted">
                      {fact.label}
                    </Text>
                    <Text as="dd" size="sm" mono truncate title={fact.value}>
                      {fact.value}
                    </Text>
                  </div>
                ))}
              </dl>
            </Stack>
          </section>

          <section aria-label="Data preview" className="flex min-h-[300px] flex-1 flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Stack direction="row" align="center" gap={2}>
                <FileSpreadsheet className="size-4 text-(--text-soft)" aria-hidden="true" />
                <Text variant="eyebrow" tone="muted">
                  Data preview
                </Text>
              </Stack>
              <Stack direction="row" align="center" gap={3}>
                <Text mono variant="caption" tone="soft">
                  {loading
                    ? 'Loading…'
                    : `Showing ${formatNumber(rows.length)} of ${formatNumber(totalRows)} rows`}
                </Text>
                <Stack direction="row" align="center" gap={1.5}>
                  <Text variant="caption" tone="soft">
                    Limit
                  </Text>
                  <ToggleGroup
                    type="single"
                    size="sm"
                    value={String(rowLimit)}
                    onValueChange={(v) => {
                      if (v) setRowLimit(Number(v) as RowLimit)
                    }}
                    aria-label="Rows shown"
                  >
                    {ROW_LIMIT_OPTIONS.map((n) => (
                      <ToggleGroupItem key={n} value={String(n)} className="text-numeric">
                        {formatNumber(n)}
                      </ToggleGroupItem>
                    ))}
                  </ToggleGroup>
                </Stack>
              </Stack>
            </div>

            {error && <Alert variant="danger" description={error} />}

            {loading ? (
              <div className="flex flex-col gap-2.5 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-4">
                {Array.from({ length: 6 }).map((_, i) => (
                  <Skeleton key={i} height={32} className="w-full" />
                ))}
              </div>
            ) : columns.length === 0 && !error ? (
              <EmptyState
                icon={<FileSpreadsheet />}
                title="No data found in this file."
              />
            ) : (
              <Table framed maxHeightClassName="max-h-[500px]" className="text-sm">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-12 text-center text-eyebrow text-(--text-muted)">
                      #
                    </TableHead>
                    {columns.map((col, i) => (
                      <TableHead
                        key={i}
                        className="min-w-28 whitespace-nowrap text-left text-eyebrow text-(--text-muted)"
                      >
                        {col}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row, ri) => (
                    <TableRow key={ri}>
                      <TableCell className="text-center text-numeric text-(--text-muted)">
                        {ri + 1}
                      </TableCell>
                      {columns.map((col, ci) => (
                        <TableCell
                          key={ci}
                          className="text-numeric text-(--text-default)"
                        >
                          {row[col] ?? ''}
                        </TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
                </Table>
            )}
          </section>
        </div>

        <DialogFooter className="flex-row shrink-0 items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          {savedFeedback && (
            <Text role="status" size="xs" tone="success" className="mr-auto">
              Metadata updated successfully.
            </Text>
          )}
          <Button type="button" variant="outline" size="sm" onClick={onClose} className="h-8 rounded-[7px] px-3 text-xs">
            Close
          </Button>
          {!readOnly && (
            <Button type="button" size="sm" onClick={() => void handleSave()} loading={saving} disabled={!dirty} className="h-8 rounded-[7px] px-3.5 text-xs">
              Save changes
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

interface DatasetFact {
  label: string
  value: string
}

function formatResolution(minutes: number): string {
  return minutes % 60 === 0 ? `${minutes / 60} h` : `${minutes} min`
}

/** Read-only file facts; rows/columns prefer the loaded preview over the stored metadata. */
function datasetFacts(
  dataset: Dataset,
  counts: { rows: number | null; columns: number | null },
): DatasetFact[] {
  const meta = dataset.metadata_
  const facts: DatasetFact[] = [
    { label: 'Rows', value: formatNumber(counts.rows) },
    { label: 'Columns', value: formatNumber(counts.columns) },
  ]
  if (meta?.first_date) {
    facts.push({
      label: 'Period',
      value: meta.last_date
        ? `${formatDate(meta.first_date)} – ${formatDate(meta.last_date)}`
        : formatDate(meta.first_date),
    })
  }
  if (meta?.resolution_minutes) {
    facts.push({ label: 'Resolution', value: formatResolution(meta.resolution_minutes) })
  }
  facts.push(
    { label: 'Created', value: formatDateTime(dataset.created_at) },
    { label: 'Updated', value: formatDateTime(dataset.updated_at) },
  )
  return facts
}
