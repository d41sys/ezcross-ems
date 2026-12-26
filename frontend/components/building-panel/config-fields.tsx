'use client'

import { useId, useState, type ReactNode } from 'react'
import {
  Alert,
  Collapse,
  FieldLabel,
  FileUpload,
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
  Separator,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import type { BuildingProfileKind, BuildingProfileSummary } from '@/lib/api/comparisons'
import type { Dataset } from '@/lib/api/datasets'
import { formatNumber } from '@/lib/formatters'

// ── Section ──────────────────────────────────────────────────────────────────

export function FormSection({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        {/* Eyebrow + hairline rule: sections read as one list of settings, not stacked cards. */}
        <div className="flex items-center gap-3">
          <Text variant="eyebrow" as="h3" className="shrink-0">
            {title}
          </Text>
          <Separator className="min-w-0 flex-1" />
        </div>
        {description ? (
          <Text size="sm" tone="muted" leading="relaxed">
            {description}
          </Text>
        ) : null}
      </div>
      {children}
    </section>
  )
}

// ── Numeric parameter row ────────────────────────────────────────────────────

/** Units too long for the narrow input get a shorter spelling. */
const SHORT_UNIT: Record<string, string> = { 'kW/time-step': 'kW/step' }

export interface ParamRowProps {
  label: string
  hint?: string
  unit?: string
  value: string | number
  min?: number
  max?: number
  step?: number
  onChange: (raw: string) => void
}

/** One attribute per row: label on the left, a small numeric input with its unit on the right. */
export function ParamRow({ label, hint, unit, value, min, max, step, onChange }: ParamRowProps) {
  const id = useId()
  const hintId = hint ? `${id}-hint` : undefined
  const suffix = unit ? (SHORT_UNIT[unit] ?? unit) : ''
  return (
    <div className="flex min-h-8 items-center justify-between gap-3" data-testid="param-row">
      <div className="flex min-w-0 flex-col gap-0.5">
        <FieldLabel htmlFor={id} className="truncate text-xs font-normal text-(--text-soft)">
          {label}
        </FieldLabel>
        {hint ? (
          <Text id={hintId} size="xs" tone="muted" className="leading-snug text-pretty">
            {hint}
          </Text>
        ) : null}
      </div>
      <InputGroup className="h-7 w-28 shrink-0">
        <InputGroupInput
          id={id}
          type="number"
          inputMode="decimal"
          min={min}
          max={max}
          step={step}
          value={value}
          aria-describedby={hintId}
          onChange={(event) => onChange(event.target.value)}
          className="min-w-0 px-2 text-right text-numeric text-xs [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
        />
        {suffix ? (
          <InputGroupAddon align="inline-end" className="pr-2 pl-0">
            <InputGroupText className="text-[11px]">{suffix}</InputGroupText>
          </InputGroupAddon>
        ) : null}
      </InputGroup>
    </div>
  )
}

function UploadButton({
  label,
  accept,
  uploading,
  hasFile,
  onUpload,
}: {
  label: string
  accept?: string
  uploading: boolean
  hasFile: boolean
  onUpload: (file: File) => void
}) {
  return (
    <FileUpload
      variant="button"
      inputLabel={label}
      accept={accept}
      disabled={uploading}
      buttonVariant="outline"
      buttonSize="sm"
      buttonClassName="shrink-0"
      onSelect={onUpload}
      icon={uploading ? <Spinner variant="ring" size="xs" ariaLabel="Uploading" /> : undefined}
    >
      {uploading ? 'Uploading…' : hasFile ? 'Replace' : 'Upload'}
    </FileUpload>
  )
}

// ── Profile source ───────────────────────────────────────────────────────────

const DATASET_CATEGORY: Record<BuildingProfileKind, Dataset['category']> = { demand: 'DEMAND', pv: 'PV' }
const NOUN: Record<BuildingProfileKind, string> = { demand: 'demand', pv: 'PV' }

/**
 * Experiments read the building's stored full-year (8,760 h) profile of their run year, so the sources
 * are the ways to store one: a workspace dataset, a CSV file or a forecast run covering a whole year.
 */
type ProfileSourceMode = 'dataset' | 'file' | 'forecast'

/** The upload made from this dialog: a workspace dataset or a CSV file. */
export interface AppliedProfile {
  datasetId: number | null
  /** Dataset or file name. */
  origin: string
  /** Year the backend read from the timestamps. */
  year: number
}

export interface ProfileSourceFieldProps {
  title: string
  kind: BuildingProfileKind
  /** Workspace datasets (`null` while loading, or when loading failed). */
  datasets: readonly Dataset[] | null
  datasetsFailed?: boolean
  /** Profiles stored for the building, one per kind and year (`null` while loading); the newest is the one shown. */
  stored: readonly BuildingProfileSummary[] | null
  applied: AppliedProfile | null
  applying: boolean
  error: string | null
  accept?: string
  /** Upload the dataset's values as the building's profile. */
  onApplyDataset: (dataset: Dataset) => void
  onUpload: (file: File) => void
  /** Content of the Forecast source (its toggle shows only when given). */
  forecast?: ReactNode
}

/**
 * An hourly profile for experiments: store workspace data, a CSV or forecast values per year.
 * Each stored year is kept; an experiment reads the profile matching its run year.
 */
export function ProfileSourceField({
  title,
  kind,
  datasets,
  datasetsFailed = false,
  stored,
  applied,
  applying,
  error,
  accept,
  onApplyDataset,
  onUpload,
  forecast,
}: ProfileSourceFieldProps) {
  const id = useId()
  // Only CSV datasets can go through the profile upload.
  const options = (datasets ?? []).filter((d) => d.category === DATASET_CATEGORY[kind] && d.file_type === 'CSV')
  const inUse = (stored ?? []).filter((p) => p.kind === kind).reduce<BuildingProfileSummary | null>((newest, p) => (newest && newest.year >= p.year ? newest : p), null)
  const shadowed = applied && inUse && applied.year < inUse.year

  const [mode, setMode] = useState<ProfileSourceMode>('dataset')

  return (
    <div role="group" aria-label={title} className="flex flex-col gap-2">
      <div className="flex flex-col gap-1.5">
        <Text size="xs" weight="medium" tone="soft">
          {title}
        </Text>
        <ToggleGroup
          type="single"
          size="sm"
          equalWidth
          aria-label={`${title} source`}
          value={mode}
          onValueChange={(next) => next && setMode(next as ProfileSourceMode)}
          className="w-full"
        >
          <ToggleGroupItem value="dataset">Dataset</ToggleGroupItem>
          <ToggleGroupItem value="file">Upload file</ToggleGroupItem>
          {forecast ? <ToggleGroupItem value="forecast">Forecast</ToggleGroupItem> : null}
        </ToggleGroup>
      </div>

      <div>
        <Collapse open={mode === 'dataset'} innerClassName="-m-1 p-1">
          <Select
            value={applied?.datasetId == null ? '' : String(applied.datasetId)}
            onValueChange={(next) => {
              const dataset = options.find((d) => String(d.id) === next)
              if (dataset) onApplyDataset(dataset)
            }}
            disabled={datasets === null || applying || options.length === 0}
          >
            <SelectTrigger id={`${id}-dataset`} aria-label={`${title} dataset`} className="text-xs">
              <SelectValue placeholder={datasetsFailed && datasets === null ? 'Datasets could not be loaded' : datasets === null ? 'Loading…' : options.length ? 'Select a dataset' : `No ${NOUN[kind]} CSV datasets yet`} />
            </SelectTrigger>
            <SelectContent>
              {options.map((d) => (
                <SelectItem key={d.id} value={String(d.id)}>
                  <span className="flex items-center gap-3">
                    <Text as="span" size="sm">
                      {d.name}
                    </Text>
                    <Text as="span" size="xs" mono tone="muted">
                      {d.row_count == null ? d.file_type : `${formatNumber(d.row_count)} rows`}
                    </Text>
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Collapse>
        <Collapse open={mode === 'file'} innerClassName="-m-1 p-1">
          <div className="flex min-h-9 items-center justify-between gap-4">
            <Text size="xs" tone="muted" className="min-w-0">
              CSV with 8,760 hourly values (or 15-min, averaged to hours).
            </Text>
            <UploadButton label={`Upload ${title.toLowerCase()}`} accept={accept} uploading={applying} hasFile={Boolean(inUse)} onUpload={onUpload} />
          </div>
        </Collapse>
        {forecast ? (
          <Collapse open={mode === 'forecast'} innerClassName="-m-1 p-1">
            {forecast}
          </Collapse>
        ) : null}
      </div>

      <div role="status" className="flex min-w-0">
        {applying ? (
          <Text size="xs" tone="muted" truncate>
            Uploading the values as this building&apos;s {NOUN[kind]} profile…
          </Text>
        ) : inUse ? (
          <Text size="xs" tone="muted" leading="relaxed" className="text-pretty">
            Stored{' '}
            <Text as="span" mono>
              {inUse.year}
            </Text>{' '}
            profile ·{' '}
            <Text as="span" mono>
              {formatNumber(inUse.row_count)} h
            </Text>
            {applied && !shadowed ? (
              <>
                {' '}
                from{' '}
                <Text as="span" weight="medium">
                  {applied.origin}
                </Text>
              </>
            ) : null}
          </Text>
        ) : stored ? (
          <Text size="xs" tone="muted" truncate>
            No {NOUN[kind]} profile uploaded yet
          </Text>
        ) : null}
      </div>
      {shadowed ? (
        <Alert
          variant="warning"
          description={`${applied.origin} was stored as ${applied.year}. Set the experiment year to ${applied.year} to use it; the latest stored profile is ${inUse.year}.`}
        />
      ) : null}
      {error ? <Alert variant="danger" description={error} /> : null}
    </div>
  )
}
