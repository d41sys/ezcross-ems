'use client'

import { useEffect, useMemo, useState, type Ref } from 'react'
import { ArrowRight, Calendar as CalendarIcon, LineChart } from '@/components/ui/solar-icons'
import { formatTypedDate, parseTypedRange } from './date-input'
import {
  Badge,
  Button,
  CardStat,
  EmptyState,
  Field,
  FieldLabel,
  Select,
  SelectContent,
  Separator,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Stack,
  Text,
  Calendar,
  Input,
  Popover,
  PopoverAnchor,
  PopoverContent,
  PopoverTrigger,
  parseLocalDateString,
  toLocalDateString,
} from '@/components/ui'
import {
  DayNavigator,
  EnergyTimeSeriesChart,
  formatDayTitle,
  type EnergyTimeSeriesHighlight,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'
import type { EnergyTimeSeriesView } from '@/components/charts/energy-time-series-link'
import { forecastSeries } from '@/components/charts/forecast-series'
import { getForecastSeries, type EDAProfile, type ForecastSeriesDay } from '@/lib/api/forecast-tasks'
import { formatNumber, formatPercent } from '@/lib/formatters'
import { cn } from '@/lib/utils'

const DAY_MS = 86_400_000

interface ProfilePreviewProps {
  profile: EDAProfile | null
  /** Saved task the profile belongs to; the Day view reads native rows through it. */
  taskId: number | null
  token: string
  unit: string
  /** A new source is being analysed: the card waits for it. */
  analyzing: boolean
  /** The target changed and the profile is being recomputed in place. */
  reprofiling: boolean
  targetColumn: string
  targetOptions: string[]
  onTargetChange: (column: string) => void
  targetRef: Ref<HTMLButtonElement>
  targetError?: string
  onOpenAnalysis: () => void
  /** Test range (inclusive `YYYY-MM-DD`); training is everything before it. */
  testStart: string | null
  testEnd: string | null
  onTestRangeChange: (start: string, end: string) => void
  /**
   * History the chosen pretrained model was fitted on (inclusive `YYYY-MM-DD`) and its name; replaces the
   * default training highlight. Null for models fitted on this dataset at run time.
   */
  trainingPeriod: { start: string; end: string; modelName: string } | null
  /** Lookback of the chosen model in days: shaded right before the test range. Null when it has none. */
  lookbackDays: number | null
}

/** `YYYY-MM-DD` → whole days after `from` (both local calendar dates). */
function dayOffset(from: string, to: string): number {
  const a = parseLocalDateString(from)
  const b = parseLocalDateString(to)
  return a && b ? Math.round((b.getTime() - a.getTime()) / DAY_MS) : 0
}

function addDays(date: string, days: number): string {
  const d = parseLocalDateString(date)
  if (!d) return date
  const next = new Date(d.getFullYear(), d.getMonth(), d.getDate() + days)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${next.getFullYear()}-${pad(next.getMonth() + 1)}-${pad(next.getDate())}`
}

/** Readable edge label: `Mon 03 Mar 2025` for a date, plus `· 00:15` when the label carries a time. */
function formatEdge(label: string | undefined): string {
  if (!label) return ''
  const [datePart, timePart] = label.split(' ')
  const date = parseLocalDateString(datePart)
  if (!date) return label
  const day = date.toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' })
  return timePart ? `${day} · ${timePart}` : day
}

/**
 * Card 3 body: the profiled target series full width (All time = daily mean with its min–max band,
 * Day = native rows of one day), first / last timestamp under the plot, the target column picker and
 * the headline quality numbers. Empty until a dataset has been profiled.
 */
export function ProfilePreview({
  profile,
  taskId,
  token,
  unit,
  analyzing,
  reprofiling,
  targetColumn,
  targetOptions,
  onTargetChange,
  targetRef,
  targetError,
  onOpenAnalysis,
  testStart,
  testEnd,
  onTestRangeChange,
  trainingPeriod,
  lookbackDays,
}: ProfilePreviewProps) {
  const [view, setView] = useState<EnergyTimeSeriesView>('year')
  const [date, setDate] = useState<string | null>(null)
  const [day, setDay] = useState<{ key: string; data: ForecastSeriesDay | null; error: string | null } | null>(null)

  const overview = profile?.daily_overview
  const firstDate = overview?.[0]?.date ?? profile?.time_coverage.start?.slice(0, 10) ?? null
  const lastDate = overview?.[overview.length - 1]?.date ?? profile?.time_coverage.end?.slice(0, 10) ?? null
  const dayCount = firstDate && lastDate ? dayOffset(firstDate, lastDate) + 1 : 0
  const canShowDays = taskId != null && dayCount > 0

  // A new profile (another dataset or target) starts again on the overview.
  const [profileKey, setProfileKey] = useState(profile)
  if (profile !== profileKey) {
    setProfileKey(profile)
    setView('year')
    setDate(null)
    setDay(null)
  }

  // The day being shown; `last` until the first answer names the last day with data.
  const dayKey = `${taskId}:${date ?? 'last'}`
  const dayLoading = view === 'day' && day?.key !== dayKey
  useEffect(() => {
    if (view !== 'day' || taskId == null || !profile || !token || day?.key === dayKey) return
    let live = true
    getForecastSeries(taskId, date, token)
      .then((next) => {
        if (!live) return
        // Keyed by the date it answered for, so resolving "last" does not fetch the same day again.
        setDay({ key: `${taskId}:${next.date}`, data: next, error: null })
        if (date == null) setDate(next.date)
      })
      .catch((err: unknown) => {
        if (live) setDay({ key: dayKey, data: null, error: err instanceof Error ? err.message : 'This day could not be loaded.' })
      })
    return () => {
      live = false
    }
  }, [view, date, taskId, profile, token, day?.key, dayKey])
  const dayData = day?.data ?? null
  const dayError = day?.key === dayKey ? day.error : null

  const chart = useMemo((): { labels: string[]; series: EnergyTimeSeriesSeries[] } => {
    if (view === 'day') {
      const points = dayData?.points ?? []
      return {
        labels: points.map((p) => p.timestamp.slice(0, 16).replace('T', ' ')),
        series: forecastSeries({ actual: points.map((p) => p.value), unit, actualLabel: targetColumn || 'Target' }),
      }
    }
    if (overview && overview.length > 0) {
      const values = (pick: 'mean' | 'min' | 'max') => overview.map((d) => d[pick] ?? Number.NaN)
      return {
        labels: overview.map((d) => d.date),
        series: [
          { id: 'range', label: 'Daily min–max', unit, axis: 'power', color: 'var(--series-cat-1)', fillOpacity: 0.16, lower: values('min'), values: values('max') },
          { id: 'mean', label: 'Daily mean', unit, axis: 'power', color: 'var(--series-cat-1)', fillOpacity: 0, values: values('mean') },
        ],
      }
    }
    // Profiles saved before the daily overview existed only carry a sampled line.
    const points = profile?.line_chart ?? []
    return {
      labels: points.map((p) => p.timestamp.slice(0, 16).replace('T', ' ')),
      series: forecastSeries({ actual: points.map((p) => p.value), unit, actualLabel: targetColumn || 'Target' }),
    }
  }, [view, dayData, overview, profile, unit, targetColumn])

  // Training data: the chosen pretrained model's own fitting period when it has one, else the first calendar
  // year of the history (2024 for the Innova data). The test range is drawn on its own. Both by day index
  // on the All-time chart.
  const trainingYear = firstDate?.slice(0, 4) ?? null
  const highlights: EnergyTimeSeriesHighlight[] = []
  if (view !== 'day' && overview && overview.length > 0) {
    const trainingDays = overview
      .map((d, i) =>
        (trainingPeriod ? d.date >= trainingPeriod.start && d.date <= trainingPeriod.end : d.date.startsWith(trainingYear ?? '-')) ? i : -1,
      )
      .filter((i) => i >= 0)
    if (trainingDays.length > 0) {
      highlights.push({
        from: trainingDays[0],
        to: trainingDays[trainingDays.length - 1],
        label: trainingPeriod ? `${trainingPeriod.modelName} training data` : `Training data · ${trainingYear}`,
        color: 'var(--series-cat-1)',
        opacity: 0.1,
      })
    }
    // The history the first test-day forecast reads: `lookbackDays` whole days right before the test range.
    if (lookbackDays && testStart) {
      const lookbackStart = addDays(testStart, -lookbackDays)
      const from = overview.findIndex((d) => d.date >= lookbackStart)
      const to = overview.findIndex((d) => d.date >= testStart) - 1
      if (from >= 0 && to >= from) {
        highlights.push({ from, to, label: 'Lookback', color: 'var(--accent-solid)', opacity: 0.22 })
      }
    }
    if (testStart && testEnd) {
      const start = overview.findIndex((d) => d.date >= testStart)
      const endAfter = overview.findIndex((d) => d.date > testEnd)
      const end = endAfter === -1 ? overview.length - 1 : endAfter - 1
      if (start >= 0 && end >= start) {
        highlights.push({ from: start, to: end, label: 'Test', color: 'var(--warning-solid)', opacity: 0.18, labelPosition: 'insideTopRight' })
      }
    }
  }
  const dayRole = !date
    ? null
    : testStart && testEnd && date >= testStart && date <= testEnd
      ? 'Test day'
      : trainingPeriod
        ? date >= trainingPeriod.start && date <= trainingPeriod.end
          ? 'Training day'
          : null
        : trainingYear && date.startsWith(trainingYear)
        ? 'Training day'
        : null

  if (!profile) {
    return (
      <EmptyState
        variant="dashed"
        icon={analyzing ? <Spinner size="sm" ariaLabel="Analyzing" /> : <LineChart />}
        title={analyzing ? 'Analyzing the dataset…' : 'No profile yet'}
        description={
          analyzing
            ? 'The series, target and quality checks appear here as soon as profiling finishes.'
            : 'Pick a dataset under Historical data and press "Profile selected dataset".'
        }
      />
    )
  }

  const dayIndex = view === 'day' && date && firstDate ? dayOffset(firstDate, date) : Math.max(0, dayCount - 1)
  const startDate = firstDate ? parseLocalDateString(firstDate) ?? undefined : undefined
  const busy = reprofiling || (view === 'day' && dayLoading)

  return (
    <Stack gap={4}>
      {/* One line: the day's role (or re-profiling) on the left, the view controls on the right.
          "Profiled" already shows under Historical data, so it is not repeated here. */}
      <div className="flex min-h-10 items-center justify-between gap-3">
        <Stack direction="row" align="center" gap={2} className="min-w-0">
          {reprofiling && (
            <Badge status="running" size="sm">
              Re-profiling
            </Badge>
          )}
          {view === 'day' && dayRole && (
            <Badge variant={dayRole === 'Test day' ? 'warning' : 'neutral'} size="sm">
              {dayRole}
            </Badge>
          )}
          {busy && <Spinner size="xs" ariaLabel="Loading series" />}
        </Stack>
        <Stack direction="row" align="center" gap={2} className="shrink-0">
          {canShowDays && (
            <DayNavigator
              day={dayIndex}
              dayCount={dayCount}
              onDayChange={(index) => firstDate && setDate(addDays(firstDate, index))}
              view={view}
              onViewChange={setView}
              dayTitle={formatDayTitle(dayIndex, startDate)}
              startDate={startDate}
              rangeLabel="All time"
            />
          )}
          <Button variant="ghost" size="sm" onClick={onOpenAnalysis} className="gap-1.5 px-3">
            Detailed analysis
            <ArrowRight className="size-3.5" aria-hidden="true" />
          </Button>
        </Stack>
      </div>

      <div className={cn('transition-opacity duration-200', busy && 'opacity-60')}>
        <EnergyTimeSeriesChart
          labels={chart.labels}
          series={chart.series}
          highlights={highlights}
          height={240}
          className="rounded-none border-0 bg-transparent p-0"
        />
        {chart.labels.length > 1 && (
          <Stack direction="row" justify="between" gap={4} className="px-1" aria-label="Time range">
            <Text size="xs" tone="muted" className="tabular-nums">{formatEdge(chart.labels[0])}</Text>
            <Text size="xs" tone="muted" className="tabular-nums">{formatEdge(chart.labels[chart.labels.length - 1])}</Text>
          </Stack>
        )}
        {view === 'day' && dayError && (
          <Text size="xs" tone="danger" role="alert">{dayError}</Text>
        )}
      </div>

      {/* One row: what to forecast, and which days it is scored on. */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field>
          <FieldLabel htmlFor="col-target">Target column</FieldLabel>
          <Select value={targetColumn || undefined} onValueChange={onTargetChange} disabled={reprofiling}>
            <SelectTrigger id="col-target" ref={targetRef} aria-invalid={targetError ? true : undefined}>
              <SelectValue placeholder="Choose the target column" />
            </SelectTrigger>
            <SelectContent>
              {targetOptions.map((column) => (
                <SelectItem key={column} value={column}>
                  <Text as="span" mono size="sm">{column}</Text>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {targetError && (
            <Text size="xs" tone="danger" role="alert">
              {targetError}
            </Text>
          )}
        </Field>
        <Field>
          <FieldLabel htmlFor="test-range">Test range</FieldLabel>
          <TestRangePicker
            first={firstDate}
            last={lastDate}
            start={testStart}
            end={testEnd}
            onChange={onTestRangeChange}
          />
        </Field>
      </div>

      <Separator />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <CardStat label="Resolution" value={profile.resolution} />
        <CardStat label="Missing" value={formatPercent(profile.missing_percentage, 1)} />
        <CardStat label="Duplicates" value={formatNumber(profile.duplicate_timestamps)} />
        <CardStat
          label="Seasonality"
          value={profile.daily_seasonality && profile.weekly_seasonality ? 'Daily + weekly' : profile.daily_seasonality ? 'Daily' : profile.weekly_seasonality ? 'Weekly' : 'None'}
        />
      </div>
    </Stack>
  )
}

/**
 * Test range: typed by hand ("6 Jan 2025 – 12 Jan 2025", "06/01/2025 to 12/01/2025", "2025-01-06") and read
 * back as dates on Enter or blur, or picked on the calendar. Kept inside the profiled span, always leaving at
 * least one day of history before it.
 */
function TestRangePicker({
  first,
  last,
  start,
  end,
  onChange,
}: {
  first: string | null
  last: string | null
  start: string | null
  end: string | null
  onChange: (start: string, end: string) => void
}) {
  const shown = start && end ? `${formatTypedDate(start)} – ${formatTypedDate(end)}` : ''
  const [draft, setDraft] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const days = start && end ? dayOffset(start, end) + 1 : 0
  const historyDays = first && start ? dayOffset(first, start) : 0
  const disabled = !first || !last

  const clamp = (d: string) => (first && d <= first ? addDays(first, 1) : last && d > last ? last : d)
  const apply = (from: string, to: string) => {
    onChange(clamp(from), clamp(to))
    setDraft(null)
    setError(null)
  }
  const commit = () => {
    if (draft == null) return
    const range = parseTypedRange(draft, Number((last ?? first ?? '2025').slice(0, 4)))
    if (!range) {
      setError('Type two dates, e.g. 6 Jan 2025 – 12 Jan 2025')
      return
    }
    apply(range.start, range.end)
  }
  const calendarValue = start && end ? { from: parseLocalDateString(start) ?? undefined, to: parseLocalDateString(end) ?? undefined } : undefined

  return (
    <Stack gap={1}>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverAnchor asChild>
          <div className="relative">
            <Input
              id="test-range"
              value={draft ?? shown}
              placeholder="6 Jan 2025 – 12 Jan 2025"
              disabled={disabled}
              aria-invalid={error ? true : undefined}
              className="pr-11 tabular-nums"
              onChange={(e) => {
                setDraft(e.target.value)
                setError(null)
              }}
              onBlur={commit}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commit()
                if (e.key === 'Escape') {
                  setDraft(null)
                  setError(null)
                }
              }}
            />
            <PopoverTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={disabled}
                aria-label="Pick the test range on a calendar"
                className="absolute right-0.5 top-1/2 size-6 -translate-y-1/2 text-(--text-muted) hover:text-(--text-default)"
              >
                <CalendarIcon className="size-4" aria-hidden="true" />
              </Button>
            </PopoverTrigger>
          </div>
        </PopoverAnchor>
        <PopoverContent align="end" className="w-auto p-3">
          <Calendar
            mode="range"
            numberOfMonths={2}
            selected={calendarValue}
            defaultMonth={calendarValue?.from}
            onSelect={(range) => {
              if (!range?.from) return
              apply(toLocalDateString(range.from), toLocalDateString(range.to ?? range.from))
            }}
          />
        </PopoverContent>
      </Popover>
      {error ? (
        <Text size="xs" tone="danger" role="alert">
          {error}
        </Text>
      ) : days > 0 ? (
        <Text size="xs" tone="muted">
          <Text as="span" tone="default" className="tabular-nums">{days}</Text> test day{days === 1 ? '' : 's'} ·{' '}
          <Text as="span" tone="default" className="tabular-nums">{historyDays}</Text> day{historyDays === 1 ? '' : 's'} of history before it
        </Text>
      ) : null}
    </Stack>
  )
}
