'use client'

import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronUp, Database } from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  Card,
  Checkbox,
  Collapse,
  EmptyState,
  FieldLabel,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@/components/ui'
import {
  PANEL_GROUP_CLASS,
  PANEL_GROUP_INNER_CLASS,
} from '@/lib/panel-disclosure'
import { RESOURCE_HREF } from '@/components/layout/resource-tabs'
import { COVARIATE_PRESETS } from '../covariate-presets'
import { cn } from '@/lib/utils'
import type { ServiceType } from '@/lib/api/experiments'
import type { Dataset } from '@/lib/api/datasets'

const VALIDATION_OPTIONS: { days: number; label: string; description: string }[] = [
  { days: 14, label: '14 days', description: '~2 weeks held out for validation' },
  { days: 30, label: '30 days', description: '~1 month held out for validation' },
  { days: 60, label: '60 days', description: '~2 months — notebook default' },
  { days: 90, label: '90 days', description: '~3 months held out for validation' },
  { days: 180, label: '180 days', description: '~6 months held out for validation' },
]

const HORIZON_PRESETS: { label: string; minutes: number }[] = [
  { label: '15 min', minutes: 15 },
  { label: '1 hour', minutes: 60 },
  { label: '6 hours', minutes: 360 },
  { label: '12 hours', minutes: 720 },
  { label: '24 hours', minutes: 1440 },
]

const DEFAULT_HORIZON_MINUTES = 1440

function formatResolution(minutes: number): string {
  if (minutes % 60 === 0) return `${minutes / 60} h`
  return `${minutes} min`
}

function stepsForDuration(minutes: number, resolutionMinutes: number): number {
  return Math.max(1, Math.ceil(minutes / resolutionMinutes))
}

type WeatherSource = 'off' | 'open_meteo' | 'csv'

interface StepDatasetProps {
  datasets: Dataset[]
  value: number | null
  service: ServiceType | null
  targetColumn: string | null
  baselineColumn: string | null
  covariateColumns: string[]
  forecastHorizonDays: number
  forecastHorizonSteps: number | null
  weatherSource?: WeatherSource
  onChange: (id: number) => void
  onTargetColumnChange: (column: string | null) => void
  onBaselineColumnChange: (column: string | null) => void
  onCovariateColumnsChange: (columns: string[]) => void
  onForecastHorizonChange: (days: number) => void
  onForecastHorizonStepsChange: (steps: number) => void
  onWeatherSourceChange?: (source: WeatherSource) => void
}

const CovariateOption = memo(function CovariateOption({
  column,
  selected,
  onToggle,
}: {
  column: string
  selected: boolean
  onToggle: (column: string) => void
}) {
  const handleToggle = useCallback(() => {
    onToggle(column)
  }, [column, onToggle])

  return (
    <FieldLabel htmlFor={`forecast-covariate-${column}`} className="flex items-center gap-2 cursor-pointer">
      <Checkbox
        id={`forecast-covariate-${column}`}
        checked={selected}
        onCheckedChange={handleToggle}
        className="min-w-0"
      />
      <Text size="sm">{column}</Text>
    </FieldLabel>
  )
})

function CardSection({
  title,
  subtitle,
  children,
  defaultExpanded = true,
}: {
  title: string
  subtitle: string
  children: React.ReactNode
  defaultExpanded?: boolean
}) {
  const [expanded, setExpanded] = useState(defaultExpanded)

  return (
    <div className={PANEL_GROUP_CLASS}>
      <Button
        type="button"
        variant="ghost"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between px-3 py-2.5 text-left"
      >
        <div>
          <Text size="sm" weight="semibold" className="text-(--text-default)">
            {title}
          </Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            {subtitle}
          </Text>
        </div>
        {expanded ? (
          <ChevronUp className="size-4 shrink-0 text-(--text-soft)" />
        ) : (
          <ChevronDown className="size-4 shrink-0 text-(--text-soft)" />
        )}
      </Button>
      <Collapse open={expanded} lazy>
        <div className={PANEL_GROUP_INNER_CLASS}>{children}</div>
      </Collapse>
    </div>
  )
}

const WEATHER_SOURCE_OPTIONS: { value: WeatherSource; label: string; description: string }[] = [
  { value: 'off', label: 'Off', description: 'No weather covariates' },
  { value: 'open_meteo', label: 'Open-Meteo', description: 'Crawl ERA5 archive + forecast (free, no key)' },
  { value: 'csv', label: 'Upload CSV', description: 'Use a weather-role dataset you already uploaded' },
]

export const StepDataset = memo(function StepDataset({
  datasets,
  value,
  service,
  targetColumn,
  baselineColumn,
  covariateColumns,
  forecastHorizonDays,
  forecastHorizonSteps,
  weatherSource = 'off',
  onChange,
  onTargetColumnChange,
  onBaselineColumnChange,
  onCovariateColumnsChange,
  onForecastHorizonChange,
  onForecastHorizonStepsChange,
  onWeatherSourceChange,
}: StepDatasetProps) {
  const selectedDataset = useMemo(
    () => datasets.find((ds) => ds.id === value),
    [datasets, value],
  )
  const columns = useMemo(
    () => selectedDataset?.metadata_?.columns ?? [],
    [selectedDataset],
  )
  const covariateOptions = useMemo(
    () => columns.filter((column) => column !== targetColumn),
    [columns, targetColumn],
  )
  const selectedCovariates = useMemo(
    () => new Set(covariateColumns),
    [covariateColumns],
  )
  const covariateColumnsRef = useRef(covariateColumns)
  useEffect(() => {
    covariateColumnsRef.current = covariateColumns
  }, [covariateColumns])
  const isForecasting = service === 'forecasting'
  const resolutionMinutes = selectedDataset?.metadata_?.resolution_minutes ?? 60
  const defaultHorizonSteps = stepsForDuration(DEFAULT_HORIZON_MINUTES, resolutionMinutes)
  const selectedHorizonSteps = forecastHorizonSteps ?? defaultHorizonSteps

  const toggleCovariate = useCallback((column: string) => {
    const currentColumns = covariateColumnsRef.current
    const nextColumns = currentColumns.includes(column)
      ? currentColumns.filter((item) => item !== column)
      : [...currentColumns, column]
    onCovariateColumnsChange(nextColumns)
  }, [onCovariateColumnsChange])

  const [categoryFilter, setCategoryFilter] = useState<'demand' | 'tariff' | 'all'>('all')
  const baselineInDataset = baselineColumn !== null

  const filteredDatasets = useMemo(() => {
    if (!isForecasting || categoryFilter === 'all') return datasets
    return datasets.filter((ds) => ds.category.toLowerCase() === categoryFilter)
  }, [datasets, categoryFilter, isForecasting])

  const isSelectedDatasetVisible = useMemo(() => {
    if (!selectedDataset) return false
    if (!isForecasting || categoryFilter === 'all') return true
    return selectedDataset.category.toLowerCase() === categoryFilter
  }, [selectedDataset, categoryFilter, isForecasting])

  return (
    <div className="flex flex-col gap-4">
      {/* Forecasting Type Selection - Load or Pricing */}
      {isForecasting && (
        <CardSection
          title="Forecasting type"
          subtitle="Choose what you want to forecast."
        >
          <div className="flex flex-col gap-2">
            <Card
              selectable
              selected={categoryFilter === 'demand'}
              onClick={() => setCategoryFilter('demand')}
              className="p-4"
            >
              <div className="flex items-start gap-3">
                <Database className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <Text weight="medium" size="sm" className="text-(--text-default)">
                    Load forecasting
                  </Text>
                  <Text size="sm" tone="soft" className="mt-0.5">
                    Forecast building energy demand and consumption patterns
                  </Text>
                </div>
              </div>
            </Card>
            <Card
              selectable
              selected={categoryFilter === 'tariff'}
              onClick={() => setCategoryFilter('tariff')}
              className="p-4"
            >
              <div className="flex items-start gap-3">
                <Database className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <Text weight="medium" size="sm" className="text-(--text-default)">
                    Pricing forecasting
                  </Text>
                  <Text size="sm" tone="soft" className="mt-0.5">
                    Forecast electricity tariffs and market prices
                  </Text>
                </div>
              </div>
            </Card>
          </div>
        </CardSection>
      )}

      {/* Historical Dataset */}
      <Collapse open={!isForecasting || categoryFilter !== 'all'} className="-mt-4" innerClassName="pt-4">
        <CardSection
          title="Historical dataset"
          subtitle="Select the time-series CSV to use."
        >
          <div className="flex flex-col gap-2">
            {filteredDatasets.length === 0 ? (
              <EmptyState
                size="compact"
                icon={<Database />}
                description={`No ${categoryFilter !== 'all' ? categoryFilter : ''} datasets found. Please select a forecasting type above.`}
              />
            ) : (
              filteredDatasets.map((ds) => (
                <Card
                  key={ds.id}
                  selectable
                  selected={value === ds.id}
                  onClick={() => onChange(ds.id)}
                  className="p-4"
                >
                  <div className="flex items-start gap-3">
                    <Database className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                      <Text weight="medium" size="sm" className="text-(--text-default)">
                        {ds.name}
                      </Text>
                      <Text size="sm" tone="soft" className="mt-0.5">
                        {ds.category.toLowerCase()}{ds.row_count != null ? ` · ${ds.row_count.toLocaleString()} rows` : ''}
                      </Text>
                    </div>
                  </div>
                </Card>
              ))
            )}
          </div>
          {/* A browser tab, so the wizard's form stays as it is while datasets are managed. */}
          <Link href={RESOURCE_HREF.datasets} external size="sm" animation="arrow" className="mt-2 inline-flex">
            Manage datasets
          </Link>
        </CardSection>
      </Collapse>

      <Collapse
        open={Boolean(isForecasting && selectedDataset && isSelectedDatasetVisible)}
        lazy
        className="-mt-4"
        innerClassName="flex flex-col gap-4 pt-4"
      >
          <CardSection
            title="Forecast target"
            subtitle="Configure which column the model predicts."
          >
            {columns.length > 0 ? (
              <div className="flex flex-col gap-3">
                <div className="flex items-center justify-between gap-4 py-1">
                  <Text size="sm" weight="medium" tone="soft" className="w-full">
                    Target column
                  </Text>
                  <Select
                    value={targetColumn ?? undefined}
                    onValueChange={(column) => {
                      onTargetColumnChange(column)
                      onCovariateColumnsChange(covariateColumns.filter((item) => item !== column))
                    }}
                  >
                    <SelectTrigger
                      aria-label="Forecast target column"
                      className="h-8 min-w-44 text-sm"
                    >
                      <SelectValue placeholder="Select column" />
                    </SelectTrigger>
                    <SelectContent>
                      {columns.map((column) => (
                        <SelectItem key={column} value={column}>
                          {column}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                {/* Baseline column selection */}
                <div className="flex items-center justify-between gap-4 py-1">
                  <div className="flex flex-col flex-[2]">
                    <Text size="sm" weight="medium" tone="soft">
                      Baseline column
                    </Text>
                    <Text size="sm" tone="soft">
                      Optional reference for comparison metrics
                    </Text>
                  </div>
                  <div className="flex items-center gap-3 flex-[1]">
                    <FieldLabel htmlFor="baseline-in-dataset" className="flex items-center gap-2 cursor-pointer">
                      <Checkbox
                        id="baseline-in-dataset"
                        checked={baselineInDataset}
                        onCheckedChange={() => {
                          if (baselineInDataset) {
                            onBaselineColumnChange(null)
                          } else {
                            const firstAvailable = columns.filter((col) => col !== targetColumn)[0]
                            onBaselineColumnChange(firstAvailable ?? null)
                          }
                        }}
                      />
                      <Text size="sm" tone="soft" className="whitespace-nowrap">
                        In dataset
                      </Text>
                    </FieldLabel>
                    <Select
                      value={baselineColumn ?? ''}
                      onValueChange={(val) => onBaselineColumnChange(val || null)}
                      disabled={!baselineInDataset}
                    >
                      <SelectTrigger
                        aria-label="Baseline column"
                        disabled={!baselineInDataset}
                        className="h-8 flex-1 text-sm"
                      >
                        <SelectValue placeholder="Select baseline" />
                      </SelectTrigger>
                      <SelectContent>
                        {columns.filter((col) => col !== targetColumn).map((column) => (
                          <SelectItem key={column} value={column}>
                            {column}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-4 py-1">
                  <Text size="sm" weight="medium" tone="soft">
                    Covariates
                  </Text>
                  <Badge size="sm" mono>{covariateColumns.length} selected</Badge>
                </div>

                {/* Covariate preset chips */}
                <div className="flex flex-wrap items-center gap-1.5">
                  <Text size="sm" tone="muted" className="mr-1">
                    Presets:
                  </Text>
                  {Object.values(COVARIATE_PRESETS).map((preset) => (
                    <Button
                      key={preset.id}
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        const matching = preset.columns.filter(
                          (col) => covariateOptions.includes(col) && col !== targetColumn,
                        )
                        onCovariateColumnsChange(matching)
                      }}
                      className="h-6 px-2 text-xs font-normal"
                    >
                      {preset.label}
                    </Button>
                  ))}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => onCovariateColumnsChange(covariateOptions)}
                    className="h-6 px-2 text-xs font-normal"
                  >
                    Select all
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => onCovariateColumnsChange([])}
                    className="h-6 px-2 text-xs font-normal"
                  >
                    Clear
                  </Button>
                </div>

                <div
                  data-scroll-region="forecast-covariates"
                  className="scrollbar-y-visible grid max-h-36 gap-1 overscroll-contain rounded-token-sm border border-(--border-subtle) bg-(--surface-subtle) p-2 [contain:layout_paint] sm:grid-cols-2"
                >
                  {covariateOptions.map((column) => (
                    <CovariateOption
                      key={column}
                      column={column}
                      selected={selectedCovariates.has(column)}
                      onToggle={toggleCovariate}
                    />
                  ))}
                  {covariateOptions.length === 0 && (
                    <Text size="sm" tone="soft">No extra columns available for covariates.</Text>
                  )}
                </div>
              </div>
            ) : (
              <Text size="sm" tone="soft" className="py-2">
                This dataset does not expose column metadata yet. Upload or select a CSV with headers to configure forecasting features.
              </Text>
            )}
          </CardSection>

          <CardSection
            title="Model source"
            subtitle="Select how algorithms obtain forecast models for this run."
          >
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-4 py-1">
                <div className="flex flex-col">
                  <Text size="sm" weight="medium" className="text-(--accent-text)">
                    Pre-trained model
                  </Text>
                  <Text size="sm" tone="soft">
                    Uses trusted engine-side artifacts when compatible.
                  </Text>
                </div>
                <Badge variant="info" size="sm">Active</Badge>
              </div>
              <div className="flex items-center justify-between gap-4 py-1 opacity-60">
                <div className="flex flex-col">
                  <Text size="sm" weight="medium" tone="soft">
                    Train new model
                  </Text>
                  <Text size="sm" tone="soft">
                    Planned for a later workflow.
                  </Text>
                </div>
                <Badge variant="neutral" size="sm">Later</Badge>
              </div>
            </div>
          </CardSection>

          {onWeatherSourceChange && (
            <CardSection
              title="Weather covariates"
              subtitle="Optionally inject weather data as known-future covariates to improve accuracy."
              defaultExpanded={false}
            >
              <div className="flex flex-col gap-2" role="radiogroup" aria-label="Weather source">
                {WEATHER_SOURCE_OPTIONS.map((option) => (
                  <Card
                    key={option.value}
                    selectable
                    selected={weatherSource === option.value}
                    onClick={() => onWeatherSourceChange(option.value)}
                    className="p-4"
                  >
                    <div>
                      <Text weight="medium" size="sm" className="text-(--text-default)">
                        {option.label}
                      </Text>
                      <Text size="sm" tone="soft" className="mt-0.5">
                        {option.description}
                      </Text>
                    </div>
                  </Card>
                ))}
              </div>
            </CardSection>
          )}

          <CardSection
            title="Forecast horizon"
            subtitle="Pick a duration; the engine receives the matching step count for the dataset cadence."
          >
            <div className="flex flex-col gap-2" role="radiogroup" aria-label="Forecast horizon">
              {HORIZON_PRESETS.map((option) => {
                const steps = stepsForDuration(option.minutes, resolutionMinutes)
                const disabled = option.minutes < resolutionMinutes
                const selected = !disabled && selectedHorizonSteps === steps
                return (
                  <Card
                    key={option.label}
                    selectable
                    selected={selected}
                    onClick={() => !disabled && onForecastHorizonStepsChange(steps)}
                    className={cn('p-4', disabled && 'opacity-50 pointer-events-none')}
                  >
                    <div>
                      <Text weight="medium" size="sm" className="text-(--text-default)">
                        {option.label}
                      </Text>
                      <Text size="sm" tone="soft" className="mt-0.5">
                        {disabled
                          ? `Needs ${formatResolution(option.minutes)} data or finer`
                          : `${steps} step${steps === 1 ? '' : 's'} at ${formatResolution(resolutionMinutes)}`}
                      </Text>
                    </div>
                  </Card>
                )
              })}
            </div>
          </CardSection>

          <CardSection
            title="Validation period"
            subtitle="Last N days of the dataset reserved for validation. The model trains on all preceding data."
          >
            <div className="flex flex-col gap-2">
              {VALIDATION_OPTIONS.map((option) => (
                <Card
                  key={option.days}
                  selectable
                  selected={forecastHorizonDays === option.days}
                  onClick={() => onForecastHorizonChange(option.days)}
                  className="p-4"
                >
                  <div>
                    <Text weight="medium" size="sm" className="text-(--text-default)">
                      {option.label}
                    </Text>
                    <Text size="sm" tone="soft" className="mt-0.5">
                      {option.description}
                    </Text>
                  </div>
                </Card>
              ))}
            </div>
            <Text size="sm" tone="soft" className="pt-2">
              Matching the notebook split: training on all data before the chosen cutoff, validating on the last {forecastHorizonDays} days day-by-day.
            </Text>
          </CardSection>
      </Collapse>
    </div>
  )
})

StepDataset.displayName = 'StepDataset'
