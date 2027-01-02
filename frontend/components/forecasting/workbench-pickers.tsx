'use client'

import { useMemo } from 'react'
import { CalendarDays } from '@/components/ui/solar-icons'
import {
  Button,
  Checkbox,
  DatePicker,
  Field,
  FieldLabel,
  FieldLegend,
  FieldSet,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
  Text,
  TimePicker,
  parseLocalDateString,
  toLocalDateString,
} from '@/components/ui'
import { browserTimeZone } from '@/lib/formatters'
import { FEATURE_CATALOG, FEATURE_SOURCES, type FeatureSource } from './forecast-options'

// ─── Feature pack ────────────────────────────────────────────────────────────

const CATALOG_IDS = new Set(FEATURE_CATALOG.map((f) => f.id))

interface FeaturePackPickerProps {
  selected: string[]
  recommended: string[]
  onChange: (next: string[]) => void
  /** Weather features the forecast-data crawl returned; other weather features are not offered. */
  crawledWeather: string[]
  /** Seasonal & calendar features are computed on request: until then the group asks first. */
  seasonal: boolean
  onSeasonalChange: (on: boolean) => void
  /**
   * Covariate columns of the historical dataset when the provider is "In file": they replace the crawled
   * weather group. Null for a crawl provider.
   */
  fileColumns: string[] | null
}

/** Source group a dataset column belongs to, from its name (Open-Meteo variables, calendar encodings, lags). */
function fileColumnSource(column: string): FeatureSource | 'other' {
  const name = column.toLowerCase()
  if (/lag|rolling/.test(name)) return 'lag'
  if (/^(hour|weekday|day_of|month|week|year|season|holiday|is_)|_(sin|cos)$/.test(name)) return 'calendar'
  if (/temperature|humidity|dew_point|precip|rain|snow|pressure|cloud|radiation|irradiance|sunshine|wind|soil|evapotranspiration|vapour|visibility|weather_code/.test(name)) {
    return 'weather'
  }
  return 'other'
}

/**
 * Covariate checklist grouped by source; recommended features (type pack or a model's trained inputs) are
 * marked. With "In file", the dataset's columns join those groups by name instead of the crawled weather,
 * and a computed feature the file already has is listed once, as the file column.
 */
export function FeaturePackPicker({ selected, recommended, onChange, crawledWeather, seasonal, onSeasonalChange, fileColumns }: FeaturePackPickerProps) {
  const fromFile = fileColumns ?? []
  // Saved tasks may carry covariates outside the catalogue and the file; keep them visible so they can be removed.
  const custom = selected.filter((id) => !CATALOG_IDS.has(id) && !fromFile.includes(id))
  const fileFeatures = (source: FeatureSource | 'other') =>
    fromFile.filter((id) => fileColumnSource(id) === source).map((id) => ({ id, description: 'Column of the historical dataset', file: true }))
  const groups = [
    ...FEATURE_SOURCES.map((source) => {
      const computed = FEATURE_CATALOG.filter(
        (f) => f.source === source.id && !fromFile.includes(f.id) && (source.id !== 'weather' || (!fileColumns && crawledWeather.includes(f.id))),
      ).map((f) => ({ ...f, file: false }))
      return {
        id: source.id,
        label: fileColumns && source.id === 'weather' ? 'Weather (in file)' : source.label,
        features: [...fileFeatures(source.id), ...computed],
      }
    }),
    { id: 'other', label: 'Other columns (in file)', features: fileFeatures('other') },
    ...(custom.length > 0
      ? [{ id: 'custom', label: 'Custom', features: custom.map((id) => ({ id, description: 'Custom covariate', file: false })) }]
      : []),
  ].filter((group) => group.features.length > 0)

  function toggle(id: string, on: boolean) {
    onChange(on ? [...selected, id] : selected.filter((f) => f !== id))
  }

  return (
    <div className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">
      {groups.map((group) => {
        const count = group.features.filter((f) => selected.includes(f.id)).length
        // Computed seasonal features ask first; calendar columns already in the file are always offered.
        const asksFirst = group.id === 'calendar' && !seasonal && group.features.every((f) => !f.file)
        return (
          <FieldSet key={group.id} className="gap-0">
            <FieldLegend className="flex w-full items-center justify-between gap-2">
              <Text as="span">{group.label}</Text>
              {asksFirst ? null : group.id === 'calendar' && seasonal ? (
                <Button variant="ghost" size="sm" className="-mr-2 h-7 px-2 text-xs" onClick={() => onSeasonalChange(false)}>
                  Remove
                </Button>
              ) : (
                <Text as="span" size="xs" tone="muted" className="tabular-nums">
                  {count}/{group.features.length}
                </Text>
              )}
            </FieldLegend>
            {asksFirst ? (
              <div className="flex flex-col items-start gap-2 pt-1">
                <Text size="xs" tone="muted" leading="snug">
                  Hour, weekday, Dutch holidays and sun elevation are not in the data file: the engine computes them from each
                  timestamp (and the site). Useful when the load follows the clock.
                </Text>
                <Button variant="outline" size="sm" onClick={() => onSeasonalChange(true)}>
                  <CalendarDays className="size-3.5" aria-hidden="true" />
                  Calculate seasonal features?
                </Button>
              </div>
            ) : (
              <div className="flex flex-col">
                {group.features.filter((f) => f.file || group.id !== 'calendar' || seasonal).map((feature) => {
                  const inputId = `feature-${feature.id}`
                  return (
                    <div key={feature.id} className="flex items-start gap-3 py-1.5">
                      <Checkbox
                        id={inputId}
                        className="mt-0.5"
                        checked={selected.includes(feature.id)}
                        onCheckedChange={(checked) => toggle(feature.id, checked === true)}
                      />
                      <FieldLabel htmlFor={inputId} className="flex min-w-0 flex-1 cursor-pointer flex-col gap-1">
                        <Text as="span" mono size="xs" weight="medium" truncate>
                          {feature.id}
                        </Text>
                        <Text as="span" size="xs" tone="muted" weight="normal" leading="snug">
                          {feature.description}
                        </Text>
                      </FieldLabel>
                      {recommended.includes(feature.id) && (
                        <Text as="span" variant="eyebrow" tone="soft" className="text-eyebrow-sm shrink-0 pt-0.5">
                          Recommended
                        </Text>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </FieldSet>
        )
      })}
    </div>
  )
}

// ─── Schedule: first run + timezone ──────────────────────────────────────────

interface FirstRunPickerProps {
  /** Local date-time, `YYYY-MM-DDTHH:mm`. */
  value: string
  onChange: (next: string) => void
}

/** First run as DS date and time pickers, kept as one local `YYYY-MM-DDTHH:mm` value. */
export function FirstRunPicker({ value, onChange }: FirstRunPickerProps) {
  const [date = '', time = '00:00'] = value.split('T')
  return (
    <div className="@container">
      <div className="grid grid-cols-1 gap-2 @[17rem]:grid-cols-[minmax(0,1fr)_7.5rem]">
        <Field className="min-w-0">
          <FieldLabel htmlFor="first-run-date">First run</FieldLabel>
          <DatePicker
            id="first-run-date"
            value={parseLocalDateString(date)}
            onChange={(d) => d && onChange(`${toLocalDateString(d)}T${time}`)}
          />
        </Field>
        <Field className="min-w-0">
          <FieldLabel htmlFor="first-run-time">Time</FieldLabel>
          <TimePicker id="first-run-time" value={time} onChange={(next) => onChange(`${date}T${next}`)} />
        </Field>
      </div>
    </div>
  )
}

/** Offset (ms) of `timeZone` from UTC at `date`: wall-clock there minus UTC. */
function zoneOffsetMs(date: Date, timeZone: string): number {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).formatToParts(date)
  const get = (type: Intl.DateTimeFormatPartTypes) => Number(parts.find((p) => p.type === type)?.value)
  return Date.UTC(get('year'), get('month') - 1, get('day'), get('hour'), get('minute'), get('second')) - date.getTime()
}

/** Wall-clock `YYYY-MM-DDTHH:mm` in `timeZone` → the instant it names (DST-aware). Unknown zone → browser zone. */
export function zonedTimeToDate(local: string, timeZone: string): Date {
  const [datePart, timePart = '00:00'] = local.split('T')
  const [y, m, d] = datePart.split('-').map(Number)
  const [h, min] = timePart.split(':').map(Number)
  const asUtc = Date.UTC(y, m - 1, d, h, min)
  try {
    // Second pass corrects a guess that landed on the other side of a DST change.
    const first = asUtc - zoneOffsetMs(new Date(asUtc), timeZone)
    return new Date(asUtc - zoneOffsetMs(new Date(first), timeZone))
  } catch {
    return new Date(local)
  }
}

/** Instant → wall-clock `YYYY-MM-DDTHH:mm` in `timeZone` (the inverse of `zonedTimeToDate`). */
export function dateToZonedTime(date: Date, timeZone: string): string {
  let shifted: Date
  try {
    shifted = new Date(date.getTime() + zoneOffsetMs(date, timeZone))
  } catch {
    shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  }
  return shifted.toISOString().slice(0, 16)
}

/** First run time, rolled forward by whole days until it is in the future. It keeps its time of day in `timeZone`. */
export function nextScheduledRun(first: Date, repeatEveryDays: number | null, now: number, timeZone: string): Date {
  if (!repeatEveryDays || first.getTime() > now) return first
  const wallClock = new Date(`${dateToZonedTime(first, timeZone)}Z`)
  let next = first
  let periods = Math.floor((now - first.getTime()) / (repeatEveryDays * 86_400_000))
  while (next.getTime() <= now) {
    const local = new Date(wallClock)
    local.setUTCDate(local.getUTCDate() + periods * repeatEveryDays)
    next = zonedTimeToDate(local.toISOString().slice(0, 16), timeZone)
    periods += 1
  }
  return next
}

function groupTimeZones(suggested: string[]) {
  const all = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  const groups = new Map<string, string[]>()
  for (const zone of all) {
    if (suggested.includes(zone)) continue
    const region = zone.includes('/') ? zone.slice(0, zone.indexOf('/')) : 'Other'
    const list = groups.get(region) ?? []
    list.push(zone)
    groups.set(region, list)
  }
  return [...groups.entries()]
}

interface TimezoneSelectProps {
  value: string
  onChange: (zone: string) => void
}

/** IANA time zone picker: browser zone and UTC first, then every zone grouped by region. */
export function TimezoneSelect({ value, onChange }: TimezoneSelectProps) {
  const suggested = useMemo(() => [...new Set([browserTimeZone(), 'UTC', value].filter(Boolean))], [value])
  const groups = useMemo(() => groupTimeZones(suggested), [suggested])
  return (
    <Field>
      <FieldLabel htmlFor="timezone">Timezone</FieldLabel>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id="timezone">
          <SelectValue />
        </SelectTrigger>
        <SelectContent className="max-h-80">
          <SelectGroup>
            <SelectLabel>Suggested</SelectLabel>
            {suggested.map((zone) => (
              <SelectItem key={zone} value={zone}>
                {zone.replaceAll('_', ' ')}
              </SelectItem>
            ))}
          </SelectGroup>
          {groups.map(([region, zones]) => (
            <SelectGroup key={region}>
              <SelectLabel>{region}</SelectLabel>
              {zones.map((zone) => (
                <SelectItem key={zone} value={zone}>
                  {zone.replaceAll('_', ' ')}
                </SelectItem>
              ))}
            </SelectGroup>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )
}
