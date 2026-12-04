'use client'

import { useMemo, useState } from 'react'
import { sameCalendarDay, type DispatchDay } from '@/components/dashboard/dispatch-days'
import type { BuildingDispatchPoint } from '@/components/experiments/results-chart'
import {
  Button,
  CalendarWorkbenchIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Text,
} from '@/components/ui'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'

type CalendarView = 'week' | 'month'

const WEEKDAYS_MON_FIRST = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'] as const

function dayKey(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function monthIndex(date: Date): number {
  return date.getFullYear() * 12 + date.getMonth()
}

function startOfIsoWeek(date: Date): Date {
  const dow = (date.getDay() + 6) % 7 // Mon = 0 .. Sun = 6
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() - dow)
}

function addDays(date: Date, delta: number): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + delta)
}

function formatMonthTitle(year: number, month: number): string {
  return new Date(year, month, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' })
}

function formatWeekHeading(start: Date, end: Date): string {
  if (start.getMonth() === end.getMonth() && start.getFullYear() === end.getFullYear()) {
    return formatMonthTitle(start.getFullYear(), start.getMonth())
  }
  const sMonth = start.toLocaleDateString('en-GB', { month: 'short' })
  const eMonth = end.toLocaleDateString('en-GB', { month: 'short' })
  return start.getFullYear() === end.getFullYear()
    ? `${sMonth} – ${eMonth} ${end.getFullYear()}`
    : `${sMonth} ${start.getFullYear()} – ${eMonth} ${end.getFullYear()}`
}

function formatShortDay(date: Date): string {
  return date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

function formatFullDay(date: Date): string {
  return date.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}

function formatSpanSubtitle(first: Date | undefined, last: Date | undefined, count: number, stepLabel: string | null): string {
  if (!first) return `${count} ${count === 1 ? 'day' : 'days'}`
  if (count <= 1 || !last || sameCalendarDay(first, last)) {
    return stepLabel ? `${formatFullDay(first)} · ${stepLabel}` : formatFullDay(first)
  }
  const sameYear = first.getFullYear() === last.getFullYear()
  const sameMonth = sameYear && first.getMonth() === last.getMonth()
  const range = sameMonth
    ? `${first.getDate()}–${last.getDate()} ${last.toLocaleDateString('en-GB', { month: 'short', year: 'numeric' })}`
    : sameYear
      ? `${formatShortDay(first)} – ${formatShortDay(last)} ${last.getFullYear()}`
      : `${formatShortDay(first)} ${first.getFullYear()} – ${formatShortDay(last)} ${last.getFullYear()}`
  return `${range} · ${count} days`
}

interface DaySummary {
  samples: number
  peakGridKw: number | null
  peakPvKw: number | null
  peakLoadKw: number | null
}

function summarizeDay(rows: readonly BuildingDispatchPoint[], from: number, to: number): DaySummary {
  let maxGrid = 0
  let maxPv = 0
  let maxLoad = 0
  let hasGrid = false
  let hasPv = false
  let hasLoad = false

  for (let i = from; i < to; i++) {
    const p = rows[i]
    if (!p) continue
    if (typeof p.gridImport === 'number' && Number.isFinite(p.gridImport)) {
      hasGrid = true
      if (p.gridImport > maxGrid) maxGrid = p.gridImport
    }
    if (typeof p.pv === 'number' && Number.isFinite(p.pv)) {
      hasPv = true
      if (p.pv > maxPv) maxPv = p.pv
    }
    if (typeof p.demand === 'number' && Number.isFinite(p.demand)) {
      hasLoad = true
      if (p.demand > maxLoad) maxLoad = p.demand
    }
  }

  return {
    samples: Math.max(0, to - from),
    peakGridKw: hasGrid ? maxGrid : null,
    peakPvKw: hasPv ? maxPv : null,
    peakLoadKw: hasLoad ? maxLoad : null,
  }
}

/** Build the exact Mon–Sun weeks covering a calendar month (4 to 6 rows). */
function buildMonthGrid(year: number, month: number): Date[] {
  const firstOfMonth = new Date(year, month, 1)
  const lastOfMonth = new Date(year, month + 1, 0)
  const gridStart = startOfIsoWeek(firstOfMonth)
  const endOffset = (6 - ((lastOfMonth.getDay() + 6) % 7)) // days until Sunday
  const gridEnd = addDays(lastOfMonth, endOffset)
  const cells: Date[] = []
  for (let d = gridStart; d <= gridEnd; d = addDays(d, 1)) {
    cells.push(d)
  }
  return cells
}

export interface DispatchCalendarProps {
  days: readonly DispatchDay[]
  dayDates: readonly Date[]
  selectedIndex: number
  onSelectIndex: (index: number) => void
  rows: readonly BuildingDispatchPoint[]
  stepLabel: string | null
}

/**
 * Purpose-built dispatch day navigator for the Home energy chart.
 * Adapts to the run length (compact Monday-first Week strip for <= 7 day runs,
 * bounded Monday-first Month grid for longer runs) with live per-day telemetry.
 */
export function DispatchCalendar({
  days,
  dayDates,
  selectedIndex,
  onSelectIndex,
  rows,
  stepLabel,
}: DispatchCalendarProps) {
  const [open, setOpen] = useState(false)
  const [viewOverride, setViewOverride] = useState<CalendarView | null>(null)
  const [cursorMonth, setCursorMonth] = useState<{ year: number; month: number } | null>(null)
  const [cursorWeekStart, setCursorWeekStart] = useState<Date | null>(null)
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null)

  const selectedDate = dayDates[selectedIndex]
  const firstDate = dayDates[0]
  const lastDate = dayDates[dayDates.length - 1]
  const defaultView: CalendarView = days.length <= 7 ? 'week' : 'month'
  const view: CalendarView = viewOverride ?? defaultView

  const dateToIndex = useMemo(() => {
    const map = new Map<string, number>()
    for (let i = 0; i < dayDates.length; i++) {
      map.set(dayKey(dayDates[i]), i)
    }
    return map
  }, [dayDates])

  const minMonth = firstDate ? monthIndex(firstDate) : 0
  const maxMonth = lastDate ? monthIndex(lastDate) : 0
  const activeMonth = useMemo(() => {
    if (cursorMonth) {
      const idx = cursorMonth.year * 12 + cursorMonth.month
      if (idx >= minMonth && idx <= maxMonth) return cursorMonth
    }
    const base = selectedDate ?? firstDate ?? new Date()
    return { year: base.getFullYear(), month: base.getMonth() }
  }, [cursorMonth, minMonth, maxMonth, selectedDate, firstDate])

  const firstWeekMs = firstDate ? startOfIsoWeek(firstDate).getTime() : 0
  const lastWeekMs = lastDate ? startOfIsoWeek(lastDate).getTime() : 0
  const activeWeekStart = useMemo(() => {
    if (cursorWeekStart) {
      const ms = cursorWeekStart.getTime()
      if (ms >= firstWeekMs && ms <= lastWeekMs) return cursorWeekStart
    }
    return startOfIsoWeek(selectedDate ?? firstDate ?? new Date())
  }, [cursorWeekStart, firstWeekMs, lastWeekMs, selectedDate, firstDate])

  const weekCells = useMemo(
    () => Array.from({ length: 7 }, (_, i) => addDays(activeWeekStart, i)),
    [activeWeekStart],
  )
  const monthCells = useMemo(
    () => buildMonthGrid(activeMonth.year, activeMonth.month),
    [activeMonth.year, activeMonth.month],
  )

  const inspectedIndex = hoveredIndex ?? selectedIndex
  const inspectedDay = days[inspectedIndex]
  const inspectedDate = dayDates[inspectedIndex]
  const inspectedSummary = useMemo(
    () => (inspectedDay ? summarizeDay(rows, inspectedDay.from, inspectedDay.to) : null),
    [rows, inspectedDay],
  )

  const canPrevMonth = activeMonth.year * 12 + activeMonth.month > minMonth
  const canNextMonth = activeMonth.year * 12 + activeMonth.month < maxMonth
  const canPrevWeek = activeWeekStart.getTime() > firstWeekMs
  const canNextWeek = activeWeekStart.getTime() < lastWeekMs
  const multiWeek = lastWeekMs > firstWeekMs

  const stepMonth = (delta: -1 | 1) => {
    const next = new Date(activeMonth.year, activeMonth.month + delta, 1)
    setCursorMonth({ year: next.getFullYear(), month: next.getMonth() })
  }

  const stepWeek = (delta: -7 | 7) => {
    setCursorWeekStart(addDays(activeWeekStart, delta))
  }

  const selectDay = (idx: number) => {
    onSelectIndex(idx)
    setHoveredIndex(null)
    setOpen(false)
  }

  const handleOpenChange = (nextOpen: boolean) => {
    setOpen(nextOpen)
    if (nextOpen) {
      setHoveredIndex(null)
      if (selectedDate) {
        setCursorMonth({ year: selectedDate.getFullYear(), month: selectedDate.getMonth() })
        setCursorWeekStart(startOfIsoWeek(selectedDate))
      }
    }
  }

  const currentDay = days[selectedIndex]
  const primaryLabel = currentDay?.title ?? `Day ${selectedIndex + 1}`
  const showInlineDateHint = !currentDay?.title && selectedDate != null

  return (
    <div
      role="group"
      aria-label="Dispatch day"
      className="inline-flex h-7 items-stretch divide-x divide-(--border-subtle) overflow-hidden rounded-sm border border-(--border-default) bg-(--surface-bg)"
    >
      <Button
        type="button"
        variant="bare"
        size="bare"
        className="flex w-7 items-center justify-center rounded-none text-(--text-soft) transition-colors duration-150 hover:bg-(--surface-subtle) hover:text-(--text-default) active:scale-100 disabled:text-(--text-muted)/55 disabled:opacity-100 disabled:hover:bg-transparent"
        aria-label="Previous day"
        disabled={selectedIndex <= 0}
        onClick={() => onSelectIndex(selectedIndex - 1)}
      >
        <ChevronLeftIcon aria-hidden="true" className="size-3.5" />
      </Button>

      <Popover open={open} onOpenChange={handleOpenChange}>
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant="bare"
            size="bare"
            role="combobox"
            aria-label="Choose day"
            aria-expanded={open}
            aria-haspopup="dialog"
            className={cn(
              'inline-flex h-full items-center gap-1.5 rounded-none px-2.5 text-xs font-medium tabular-nums text-(--text-default) transition-colors duration-150 hover:bg-(--surface-subtle) active:scale-100',
              open && 'bg-(--surface-subtle)',
            )}
          >
            <CalendarWorkbenchIcon
              aria-hidden="true"
              className={cn(
                'size-3.5 shrink-0 transition-colors duration-150',
                open ? 'text-(--accent-text)' : 'text-(--text-muted)',
              )}
            />
            <span>{primaryLabel}</span>
            {showInlineDateHint ? (
              <span className="hidden font-normal text-(--text-muted) sm:inline">
                · {formatShortDay(selectedDate)}
              </span>
            ) : null}
            {days.length > 1 ? (
              <span className="font-normal text-(--text-muted)">
                {selectedIndex + 1}/{days.length}
              </span>
            ) : null}
            <ChevronDownIcon
              aria-hidden="true"
              className={cn(
                'size-3 text-(--text-muted) transition-transform duration-150 ease-[cubic-bezier(0.16,1,0.3,1)]',
                open && 'rotate-180',
              )}
            />
          </Button>
        </PopoverTrigger>

        <PopoverContent
          align="end"
          sideOffset={6}
          className="w-[308px] overflow-hidden rounded-[12px] border border-(--border-default) bg-(--surface-bg) p-0 shadow-none"
        >
          {/* Header: vertically centered title/subtitle beside concentric Week/Month segmented tabs */}
          <div className="flex items-center justify-between gap-3 border-b border-(--border-subtle) px-3.5 py-2.5">
            <div className="min-w-0">
              <Text as="p" size="xs" weight="semibold" className="leading-4">
                Dispatch calendar
              </Text>
              <p className="mt-0.5 truncate text-[11px] tabular-nums text-(--text-muted)">
                {formatSpanSubtitle(firstDate, lastDate, days.length, stepLabel)}
              </p>
            </div>
            <div
              role="group"
              aria-label="Calendar view"
              className="inline-grid shrink-0 grid-cols-2 gap-0.5 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) p-0.5"
            >
              {(['week', 'month'] as const).map((mode) => (
                <Button
                  key={mode}
                  type="button"
                  variant="bare"
                  size="bare"
                  aria-pressed={view === mode}
                  onClick={() => setViewOverride(mode)}
                  className={cn(
                    'flex h-6 min-w-[52px] items-center justify-center rounded-[6px] px-2 text-[11px] font-medium capitalize transition-colors duration-150',
                    view === mode
                      ? 'border border-(--border-default) bg-(--surface-bg) text-(--text-default)'
                      : 'border border-transparent text-(--text-muted) hover:bg-(--surface-hover) hover:text-(--text-default)',
                  )}
                >
                  {mode}
                </Button>
              ))}
            </div>
          </div>

          {/* Calendar Body */}
          <div
            className="px-3.5 py-3"
            onMouseLeave={() => setHoveredIndex(null)}
          >
            {view === 'week' ? (
              <div className="flex flex-col gap-2.5">
                {multiWeek ? (
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium tabular-nums text-(--text-default)">
                      {formatShortDay(weekCells[0])} – {formatShortDay(weekCells[6])}
                    </span>
                    <div className="flex items-center gap-0.5">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-label="Previous week"
                        disabled={!canPrevWeek}
                        onClick={() => stepWeek(-7)}
                        className="size-6 rounded-[6px] text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                      >
                        <ChevronLeftIcon aria-hidden="true" className="size-3.5" />
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-label="Next week"
                        disabled={!canNextWeek}
                        onClick={() => stepWeek(7)}
                        className="size-6 rounded-[6px] text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                      >
                        <ChevronRightIcon aria-hidden="true" className="size-3.5" />
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center justify-between text-[11px] text-(--text-muted)">
                    <span className="font-medium text-(--text-soft)">
                      {formatWeekHeading(weekCells[0], weekCells[6])}
                    </span>
                    <span className="tabular-nums">Mon–Sun</span>
                  </div>
                )}

                <div className="grid grid-cols-7 gap-1.5" role="grid" aria-label="Dispatch week">
                  {weekCells.map((cellDate, colIdx) => {
                    const idx = dateToIndex.get(dayKey(cellDate))
                    const available = idx !== undefined
                    const selected = available && idx === selectedIndex
                    return (
                      <Button
                        key={dayKey(cellDate)}
                        type="button"
                        variant="bare"
                        size="bare"
                        disabled={!available}
                        aria-label={formatFullDay(cellDate)}
                        aria-pressed={selected || undefined}
                        onMouseEnter={() => {
                          if (available) setHoveredIndex(idx)
                        }}
                        onFocus={() => {
                          if (available) setHoveredIndex(idx)
                        }}
                        onClick={() => {
                          if (available) selectDay(idx)
                        }}
                        className={cn(
                          'flex h-auto flex-col items-center justify-center gap-1.5 rounded-[8px] border py-2 text-center transition-colors duration-150 disabled:opacity-100',
                          selected
                            ? 'border-(--interactive-primary-bg) bg-(--interactive-primary-bg) text-(--interactive-primary-text)'
                            : available
                              ? 'border-(--border-subtle) bg-(--surface-subtle) text-(--text-default) hover:border-(--interactive-selected-border) hover:bg-(--interactive-selected-bg) hover:text-(--accent-text)'
                              : 'cursor-default border-transparent bg-transparent text-(--text-muted)/60',
                        )}
                      >
                        <span
                          className={cn(
                            'text-[10px] font-medium leading-none',
                            selected ? 'text-(--interactive-primary-text)/80' : available ? 'text-(--text-muted)' : 'text-(--text-muted)/60',
                          )}
                        >
                          {WEEKDAYS_MON_FIRST[colIdx]}
                        </span>
                        <span className="text-xs font-semibold leading-none tabular-nums">
                          {cellDate.getDate()}
                        </span>
                        <span className="flex h-1 items-center justify-center" aria-hidden="true">
                          {selected ? (
                            <span className="h-1 w-3 rounded-full bg-(--interactive-primary-text)/80" />
                          ) : available ? (
                            <span className="size-1 rounded-full bg-(--interactive-primary-bg)" />
                          ) : null}
                        </span>
                      </Button>
                    )
                  })}
                </div>
              </div>
            ) : (
              <div className="flex flex-col gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-(--text-default)">
                    {formatMonthTitle(activeMonth.year, activeMonth.month)}
                  </span>
                  <div className="flex items-center gap-0.5">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      aria-label="Previous month"
                      disabled={!canPrevMonth}
                      onClick={() => stepMonth(-1)}
                      className="size-6 rounded-[6px] text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                    >
                      <ChevronLeftIcon aria-hidden="true" className="size-3.5" />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      aria-label="Next month"
                      disabled={!canNextMonth}
                      onClick={() => stepMonth(1)}
                      className="size-6 rounded-[6px] text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                    >
                      <ChevronRightIcon aria-hidden="true" className="size-3.5" />
                    </Button>
                  </div>
                </div>

                {/* Weekday header */}
                <div className="grid grid-cols-7 gap-1 text-center">
                  {WEEKDAYS_MON_FIRST.map((wd) => (
                    <span key={wd} className="py-1 text-[10px] font-medium text-(--text-muted)">
                      {wd}
                    </span>
                  ))}
                </div>

                {/* Month day cells */}
                <div className="grid grid-cols-7 gap-1" role="grid" aria-label="Dispatch month">
                  {monthCells.map((cellDate) => {
                    const inMonth = cellDate.getMonth() === activeMonth.month
                    const idx = dateToIndex.get(dayKey(cellDate))
                    const available = idx !== undefined
                    const selected = available && idx === selectedIndex
                    return (
                      <Button
                        key={dayKey(cellDate)}
                        type="button"
                        variant="bare"
                        size="bare"
                        disabled={!available}
                        aria-label={formatFullDay(cellDate)}
                        aria-pressed={selected || undefined}
                        onMouseEnter={() => {
                          if (available) setHoveredIndex(idx)
                        }}
                        onFocus={() => {
                          if (available) setHoveredIndex(idx)
                        }}
                        onClick={() => {
                          if (available) selectDay(idx)
                        }}
                        className={cn(
                          'relative flex h-8 w-full flex-col items-center justify-center rounded-[7px] border text-xs tabular-nums transition-colors duration-150 disabled:opacity-100',
                          selected
                            ? 'border-(--interactive-primary-bg) bg-(--interactive-primary-bg) font-semibold text-(--interactive-primary-text)'
                            : available
                              ? 'border-(--border-subtle) bg-(--surface-subtle) font-medium text-(--text-default) hover:border-(--interactive-selected-border) hover:bg-(--interactive-selected-bg) hover:text-(--accent-text)'
                              : inMonth
                                ? 'cursor-default border-transparent font-normal text-(--text-muted)/60'
                                : 'cursor-default border-transparent font-normal text-(--text-muted)/30',
                        )}
                      >
                        <span className="leading-none">{cellDate.getDate()}</span>
                        {available && !selected ? (
                          <span
                            aria-hidden="true"
                            className="mt-0.5 size-1 rounded-full bg-(--interactive-primary-bg)"
                          />
                        ) : null}
                      </Button>
                    )
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Live day telemetry strip */}
          {inspectedSummary && inspectedDate ? (
            <div className="mx-3.5 mb-3 flex flex-col gap-1.5 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2">
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="truncate font-medium text-(--text-default)">
                  {formatFullDay(inspectedDate)}
                </span>
                <span className="shrink-0 tabular-nums text-(--text-muted)">
                  Day {inspectedIndex + 1} of {days.length}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] tabular-nums text-(--text-muted)">
                <span>{inspectedSummary.samples} steps</span>
                {inspectedSummary.peakGridKw !== null ? (
                  <span>
                    Peak grid <strong className="font-medium text-(--text-soft)">{formatNumber(inspectedSummary.peakGridKw, 1)} kW</strong>
                  </span>
                ) : null}
                {inspectedSummary.peakPvKw !== null && inspectedSummary.peakPvKw > 0 ? (
                  <span>
                    Peak PV <strong className="font-medium text-(--text-soft)">{formatNumber(inspectedSummary.peakPvKw, 1)} kW</strong>
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}

          {/* Quick-jump footer for multi-day runs */}
          {days.length > 1 ? (
            <div className="flex items-center justify-between gap-2 border-t border-(--border-subtle) px-3.5 py-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-6 rounded-[6px] px-2 text-xs text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                disabled={selectedIndex === 0}
                onClick={() => selectDay(0)}
              >
                First day
              </Button>
              <span className="text-[11px] tabular-nums text-(--text-muted)">
                {selectedIndex + 1} / {days.length}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-6 rounded-[6px] px-2 text-xs text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)"
                disabled={selectedIndex === days.length - 1}
                onClick={() => selectDay(days.length - 1)}
              >
                Last day
              </Button>
            </div>
          ) : null}
        </PopoverContent>
      </Popover>

      <Button
        type="button"
        variant="bare"
        size="bare"
        className="flex w-7 items-center justify-center rounded-none text-(--text-soft) transition-colors duration-150 hover:bg-(--surface-subtle) hover:text-(--text-default) active:scale-100 disabled:text-(--text-muted)/55 disabled:opacity-100 disabled:hover:bg-transparent"
        aria-label="Next day"
        disabled={selectedIndex >= days.length - 1}
        onClick={() => onSelectIndex(selectedIndex + 1)}
      >
        <ChevronRightIcon aria-hidden="true" className="size-3.5" />
      </Button>
    </div>
  )
}
