"use client"

import * as React from "react"
import {
  Calendar as CalendarIcon,
  Clock,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
} from '@/components/ui/solar-icons'
import { DayPicker, getDefaultClassNames } from "react-day-picker"
import type { DayButton, DateRange } from "react-day-picker"
import * as PopoverPrimitive from "@radix-ui/react-popover"

import { cn } from "@/lib/utils"
import { Button } from "./button"
import { Text } from "./text"
import { PopoverContentContext } from "./popover"
import {
  OVERLAY_PANEL,
  OVERLAY_ANIMATION,
} from "./internal/overlay-classes"
import { SlidingHighlight } from "./internal/sliding-highlight"

/* ── Calendar (react-day-picker v9) ──────────────────────────────────────── */

function CalendarDayButton({
  className,
  day,
  modifiers,
  children,
  ...props
}: React.ComponentProps<typeof DayButton>) {
  const ref = React.useRef<HTMLButtonElement>(null)
  React.useEffect(() => {
    if (modifiers.focused) ref.current?.focus()
  }, [modifiers.focused])

  const isSelectedSingle =
    modifiers.selected &&
    !modifiers.range_start &&
    !modifiers.range_end &&
    !modifiers.range_middle
  return (
    <Button
      ref={ref}
      type="button"
      variant="bare"
      size="bare"
      aria-label={day.date.toLocaleDateString()}
      data-day={day.date.toLocaleDateString()}
      data-selected-single={isSelectedSingle || undefined}
      data-range-start={modifiers.range_start || undefined}
      data-range-end={modifiers.range_end || undefined}
      data-range-middle={modifiers.range_middle || undefined}
      data-today={modifiers.today || undefined}
      disabled={modifiers.disabled}
      className={cn(
        "relative flex size-9 items-center justify-center rounded-md text-sm text-numeric font-normal transition-colors select-none active:scale-100",
        // Hover is the calendar's sliding box (rendered in Root), not a per-day fill.
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1",
        // Outside month; before the selected styles, which win over it
        modifiers.outside && "text-(--text-muted)",
        // Today styling: ring
        modifiers.today && "ring-1 ring-(--interactive-primary-bg) font-semibold",
        // Single selected day: primary bg
        isSelectedSingle &&
          "bg-(--interactive-primary-bg) text-(--interactive-primary-text) font-semibold",
        // Range start / end
        (modifiers.range_start || modifiers.range_end) &&
          "bg-(--interactive-primary-bg) text-(--interactive-primary-text) font-semibold",
        // Range middle
        modifiers.range_middle &&
          "bg-(--surface-subtle) text-(--text-default) rounded-none",
        // Disabled
        modifiers.disabled && "opacity-30 cursor-not-allowed pointer-events-none",
        className
      )}
      {...props}
    >
      {children ?? day.date.getDate()}
    </Button>
  )
}

/**
 * Module-level so DayPicker sees a stable component type: an inline Root would remount the grid
 * (and the hover box) on every selection.
 */
function CalendarRoot({
  className,
  rootRef,
  children,
  ...props
}: React.ComponentProps<"div"> & { rootRef?: React.Ref<HTMLDivElement> }) {
  return (
    <div data-slot="calendar" ref={rootRef} className={cn("relative isolate", className)} {...props}>
      <SlidingHighlight items="button[data-day]:not(:disabled)" className="rounded-md bg-(--surface-subtle)" />
      {children}
    </div>
  )
}

export type CalendarProps = React.ComponentProps<typeof DayPicker>

function Calendar({
  className,
  classNames,
  showOutsideDays = true,
  captionLayout = "label",
  labels,
  formatters,
  components,
  ...props
}: CalendarProps) {
  const defaultClassNames = getDefaultClassNames()

  return (
    <DayPicker
      showOutsideDays={showOutsideDays}
      className={cn("group/calendar p-1 text-(--text-default)", className)}
      captionLayout={captionLayout}
      labels={{
        labelDayButton: (date) => date.toLocaleDateString(),
        ...labels,
      }}
      formatters={{
        formatMonthDropdown: (date) =>
          date.toLocaleString("default", { month: "short" }),
        ...formatters,
      }}
      classNames={{
        root: cn("w-fit", defaultClassNames.root),
        months: cn("relative flex flex-col gap-4 sm:flex-row", defaultClassNames.months),
        month: cn("flex w-full flex-col gap-3", defaultClassNames.month),
        nav: cn(
          "absolute inset-x-0 top-0 flex w-full items-center justify-between px-1",
          defaultClassNames.nav
        ),
        button_previous: cn(
          "inline-flex size-7 items-center justify-center rounded-md text-(--text-muted) hover:text-(--text-default) hover:bg-(--surface-subtle) transition-colors p-0 select-none",
          defaultClassNames.button_previous
        ),
        button_next: cn(
          "inline-flex size-7 items-center justify-center rounded-md text-(--text-muted) hover:text-(--text-default) hover:bg-(--surface-subtle) transition-colors p-0 select-none",
          defaultClassNames.button_next
        ),
        month_caption: cn(
          "flex h-7 w-full items-center justify-center px-8 text-sm font-medium select-none text-(--text-default)",
          defaultClassNames.month_caption
        ),
        dropdowns: cn(
          "flex h-7 w-full items-center justify-center gap-1.5 text-sm font-medium",
          defaultClassNames.dropdowns
        ),
        dropdown_root: cn(
          "relative rounded-md border border-(--border-default) bg-(--surface-bg) has-focus:border-ring has-focus:ring-[3px] has-focus:ring-ring/20",
          defaultClassNames.dropdown_root
        ),
        dropdown: cn("absolute inset-0 opacity-0 bg-popover", defaultClassNames.dropdown),
        caption_label: cn("select-none font-medium text-sm text-(--text-default)", defaultClassNames.caption_label),
        month_grid: cn("w-full border-collapse", defaultClassNames.month_grid),
        weekdays: cn("flex gap-0.5", defaultClassNames.weekdays),
        weekday: cn(
          "text-(--text-muted) text-eyebrow-sm size-9 flex items-center justify-center select-none text-center",
          defaultClassNames.weekday
        ),
        week: cn("flex w-full gap-0.5 mt-0.5", defaultClassNames.week),
        week_number_header: cn("size-9 select-none", defaultClassNames.week_number_header),
        week_number: cn("text-(--text-muted) select-none text-xs", defaultClassNames.week_number),
        day: cn("relative aspect-square size-9 select-none p-0 text-center text-numeric", defaultClassNames.day),
        range_start: cn("rounded-l-md", defaultClassNames.range_start),
        range_middle: cn("rounded-none", defaultClassNames.range_middle),
        range_end: cn("rounded-r-md", defaultClassNames.range_end),
        today: cn(defaultClassNames.today),
        outside: cn("text-(--text-muted)", defaultClassNames.outside),
        disabled: cn("text-(--text-muted) opacity-30 cursor-not-allowed", defaultClassNames.disabled),
        hidden: cn("invisible", defaultClassNames.hidden),
        ...classNames,
      }}
      components={{
        Root: CalendarRoot,
        Chevron: ({ className: chevronClass, orientation, ...chevronProps }) => {
          if (orientation === "left") {
            return <ChevronLeft className={cn("size-4", chevronClass)} {...chevronProps} />
          }
          if (orientation === "right") {
            return <ChevronRight className={cn("size-4", chevronClass)} {...chevronProps} />
          }
          return <ChevronDown className={cn("size-4", chevronClass)} {...chevronProps} />
        },
        DayButton: CalendarDayButton,
        ...components,
      }}
      {...props}
    />
  )
}

/* ── DatePicker (Trigger + Popover + Calendar) ───────────────────────────── */

function formatDateLabel(date: Date): string {
  return date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  })
}

/** Local calendar date → `YYYY-MM-DD` (no UTC shift, unlike `toISOString`). */
function toLocalDateString(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`
}

/** `YYYY-MM-DD` → local midnight (no UTC shift, unlike `new Date(str)`). Returns undefined for invalid input. */
function parseLocalDateString(value: string): Date | undefined {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (!match) return undefined
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  return Number.isNaN(date.getTime()) ? undefined : date
}
export interface DatePickerProps {
  value?: Date
  /** Method syntax so `(date: Date) => void` handlers are accepted; a picked day is never cleared. */
  onChange?(date: Date | undefined): void
  placeholder?: string
  disabled?: boolean
  className?: string
  id?: string
  name?: string
  inline?: boolean
  defaultOpen?: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

function DatePicker({
  value,
  onChange,
  placeholder = "Select date…",
  disabled = false,
  className,
  id,
  name,
  inline: inlineProp,
  defaultOpen = false,
  open: controlledOpen,
  onOpenChange,
}: DatePickerProps) {
  // Inside a PopoverContent the calendar renders inline (the popover is already the panel).
  const inPopover = React.useContext(PopoverContentContext)
  const inline = inlineProp ?? inPopover
  const [uncontrolledOpen, setUncontrolledOpen] = React.useState(defaultOpen)
  const isControlled = controlledOpen !== undefined
  const isOpen = isControlled ? controlledOpen : uncontrolledOpen

  const handleOpenChange = (nextOpen: boolean) => {
    if (!isControlled) setUncontrolledOpen(nextOpen)
    onOpenChange?.(nextOpen)
  }

  const handleSelect = (selectedDate: Date | undefined) => {
    // Clicking the selected day again deselects in react-day-picker; keep the current day instead.
    if (!selectedDate) return
    onChange?.(selectedDate)
    if (!inline) handleOpenChange(false)
  }

  if (inline) {
    return (
      <div
        data-slot="date-picker-inline"
        className={cn(
          "inline-block p-3",
          !inPopover && "rounded-lg border border-(--border-subtle) bg-(--surface-bg)",
          className
        )}
      >
        <Calendar
          mode="single"
          selected={value}
          onSelect={handleSelect}
          defaultMonth={value}
        />
      </div>
    )
  }

  const isoValue = value ? toLocalDateString(value) : ""

  return (
    <PopoverPrimitive.Root open={isOpen} onOpenChange={handleOpenChange}>
      {name && <input type="hidden" name={name} value={isoValue} />}
      <PopoverPrimitive.Trigger asChild>
        <Button
          type="button"
          id={id}
          variant="bare"
          size="bare"
          disabled={disabled}
          data-slot="date-picker-trigger"
          className={cn(
            "flex h-7 w-full items-center justify-between rounded-md border border-(--border-default) bg-(--surface-bg) px-2.5 text-sm font-normal text-(--text-default) text-left transition-[border-color,box-shadow] active:scale-100",
            "focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20",
            "disabled:cursor-not-allowed disabled:opacity-50",
            className
          )}
        >
          <Text as="span" mono tone={!value ? "muted" : undefined}>
            {value ? formatDateLabel(value) : placeholder}
          </Text>
          <CalendarIcon className="size-4 shrink-0 text-(--text-muted)" />
        </Button>
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          data-slot="date-picker-content"
          align="start"
          sideOffset={4}
          className={cn(
            "z-50 p-3",
            OVERLAY_PANEL,
            OVERLAY_ANIMATION
          )}
        >
          <Calendar
            mode="single"
            selected={value}
            onSelect={handleSelect}
            defaultMonth={value}
          />
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}

/* ── DateRangePicker ─────────────────────────────────────────────────────── */

export interface DateRangePickerProps {
  /** Id of the trigger, for a `<FieldLabel htmlFor>`. */
  id?: string
  value?: DateRange
  onChange?: (range: DateRange | undefined) => void
  placeholder?: string
  disabled?: boolean
  className?: string
  numberOfMonths?: number
  defaultOpen?: boolean
}

function DateRangePicker({
  id,
  value,
  onChange,
  placeholder = "Select date range…",
  disabled = false,
  className,
  numberOfMonths = 1,
  defaultOpen = false,
}: DateRangePickerProps) {
  const [open, setOpen] = React.useState(defaultOpen)

  const rangeLabel = React.useMemo(() => {
    if (!value?.from) return placeholder
    if (!value.to) return `${formatDateLabel(value.from)} – …`
    return `${formatDateLabel(value.from)} – ${formatDateLabel(value.to)}`
  }, [value, placeholder])

  return (
    <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
      <PopoverPrimitive.Trigger asChild>
        <Button
          type="button"
          variant="bare"
          size="bare"
          disabled={disabled}
          id={id}
          data-slot="date-range-picker-trigger"
          className={cn(
            "flex h-7 w-full items-center justify-between rounded-md border border-(--border-default) bg-(--surface-bg) px-2.5 text-sm font-normal text-(--text-default) text-left transition-[border-color,box-shadow] active:scale-100",
            "focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20",
            "disabled:cursor-not-allowed disabled:opacity-50",
            className
          )}
        >
          <Text as="span" mono tone={!value?.from ? "muted" : undefined}>
            {rangeLabel}
          </Text>
          <CalendarIcon className="size-4 shrink-0 text-(--text-muted)" />
        </Button>
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          data-slot="date-range-picker-content"
          align="start"
          sideOffset={4}
          className={cn("z-50 p-3", OVERLAY_PANEL, OVERLAY_ANIMATION)}
        >
          <Calendar
            mode="range"
            selected={value}
            onSelect={onChange}
            numberOfMonths={numberOfMonths}
            defaultMonth={value?.from}
          />
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}

/* ── TimePicker (Trigger + Popover + hour/minute columns) ─────────────────── */

export interface TimePickerProps {
  /** 24-hour `HH:mm`. */
  value?: string
  onChange?(value: string): void
  /** Minute list granularity; a current value off the grid is still listed. */
  minuteStep?: number
  placeholder?: string
  disabled?: boolean
  className?: string
  id?: string
  name?: string
  "aria-invalid"?: boolean
}

const pad2 = (n: number) => String(n).padStart(2, "0")

function TimeColumn({
  label,
  options,
  selected,
  onPick,
}: {
  label: string
  options: number[]
  selected: number | null
  onPick: (n: number) => void
}) {
  const listRef = React.useRef<HTMLDivElement>(null)
  // Opened popover: bring the selected entry to the top of its column (the list is the
  // entries' offset parent: it is `relative` for the sliding hover box).
  React.useLayoutEffect(() => {
    const list = listRef.current
    const active = list?.querySelector<HTMLElement>("[data-selected=true]")
    if (list && active) list.scrollTop = active.offsetTop - 4
  }, [])
  return (
    <div className="flex w-14 flex-col gap-1">
      <Text as="span" variant="eyebrow" className="px-1 text-center">
        {label}
      </Text>
      <div
        ref={listRef}
        role="group"
        aria-label={label}
        className="relative isolate flex h-56 flex-col gap-0.5 overflow-y-auto overscroll-contain p-0.5 [scrollbar-width:none]"
      >
        <SlidingHighlight items="[data-slot=button]:not([data-selected=true])" className="rounded-md bg-(--interactive-ghost-hover)" />
        {options.map((n) => {
          const isSelected = n === selected
          return (
            <Button
              key={n}
              type="button"
              variant="bare"
              size="bare"
              aria-pressed={isSelected}
              data-selected={isSelected}
              onClick={() => onPick(n)}
              className={cn(
                "h-8 shrink-0 rounded-md font-mono text-sm tabular-nums transition-colors active:scale-100",
                isSelected
                  ? "bg-(--interactive-primary-bg) text-(--interactive-primary-text)"
                  : "text-(--text-soft) hover:text-(--text-default)"
              )}
            >
              {pad2(n)}
            </Button>
          )
        })}
      </div>
    </div>
  )
}

function TimePicker({
  value,
  onChange,
  minuteStep = 5,
  placeholder = "--:--",
  disabled = false,
  className,
  id,
  name,
  "aria-invalid": ariaInvalid,
}: TimePickerProps) {
  const [open, setOpen] = React.useState(false)
  const match = /^(\d{1,2}):(\d{2})/.exec(value ?? "")
  const hour = match ? Number(match[1]) : null
  const minute = match ? Number(match[2]) : null
  const hours = Array.from({ length: 24 }, (_, h) => h)
  const minutes = Array.from({ length: Math.ceil(60 / minuteStep) }, (_, i) => i * minuteStep)
  if (minute != null && !minutes.includes(minute)) minutes.push(minute)
  minutes.sort((a, b) => a - b)

  const emit = (h: number, m: number) => onChange?.(`${pad2(h)}:${pad2(m)}`)

  return (
    <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
      {name && <input type="hidden" name={name} value={value ?? ""} />}
      <PopoverPrimitive.Trigger asChild>
        <Button
          type="button"
          id={id}
          variant="bare"
          size="bare"
          disabled={disabled}
          aria-invalid={ariaInvalid}
          data-slot="time-picker-trigger"
          className={cn(
            "flex h-7 w-full items-center justify-between gap-2 rounded-md border border-(--border-default) bg-(--surface-bg) px-2.5 text-sm font-normal text-(--text-default) text-left transition-[border-color,box-shadow] active:scale-100",
            "focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20",
            "aria-invalid:border-(--danger-solid) disabled:cursor-not-allowed disabled:opacity-50",
            className
          )}
        >
          <Text as="span" mono tone={match ? undefined : "muted"}>
            {match ? `${pad2(hour!)}:${pad2(minute!)}` : placeholder}
          </Text>
          <Clock className="size-4 shrink-0 text-(--text-muted)" />
        </Button>
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          data-slot="time-picker-content"
          align="start"
          sideOffset={4}
          className={cn("z-50 flex gap-1 p-2", OVERLAY_PANEL, OVERLAY_ANIMATION)}
        >
          <TimeColumn label="Hour" options={hours} selected={hour} onPick={(h) => emit(h, minute ?? 0)} />
          <div className="w-px self-stretch bg-(--border-subtle)" aria-hidden="true" />
          <TimeColumn
            label="Min"
            options={minutes}
            selected={minute}
            onPick={(m) => {
              emit(hour ?? 0, m)
              setOpen(false)
            }}
          />
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}

export { Calendar, CalendarDayButton, DatePicker, DateRangePicker, TimePicker, toLocalDateString, parseLocalDateString }
