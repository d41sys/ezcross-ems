import * as React from 'react'
import { AlertTriangle, Check, X } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Spinner } from './spinner'
import { Text } from './text'
import { SlidingHighlight } from './internal/sliding-highlight'

export type TimelineItemState = 'success' | 'active' | 'default' | 'error' | 'warning'

export interface TimelineItem {
  label: React.ReactNode
  description?: React.ReactNode
  /** Timestamp / duration, rendered mono (e.g. `08:20:41`, `2 min`). */
  time?: React.ReactNode
  state?: TimelineItemState
  /** Icon for `variant="icon"` (Lucide element). */
  icon?: React.ReactNode
  /** Custom marker; overrides the variant's marker. */
  marker?: React.ReactNode
  /** Extra content under the description (badges, a code line, a mini chart). */
  content?: React.ReactNode
}

export type TimelineVariant = 'default' | 'numbered' | 'icon' | 'compact' | 'card'

export interface TimelineProps {
  items: TimelineItem[]
  /**
   * - `default` status discs joined by a continuous rail (process history)
   * - `numbered` step numbers (wizard / pipeline order)
   * - `icon` a neutral icon disc per event with a status dot (activity feed)
   * - `compact` 8px dots, dense rows, mono time on the left (audit log)
   * - `card` each event body in a bordered card
   */
  variant?: TimelineVariant
  direction?: 'vertical' | 'horizontal'
  className?: string
}

/** Soft status discs: tinted fill + matching border + coloured glyph. */
const DISC: Record<TimelineItemState, string> = {
  success: 'border-(--accent-border) bg-(--accent-surface) text-(--accent-text)',
  active: 'border-(--interactive-primary-bg) bg-(--surface-bg) text-(--accent-text)',
  warning: 'border-(--warning-border) bg-(--warning-surface) text-(--warning-foreground)',
  error: 'border-(--danger-border) bg-(--danger-surface) text-(--danger-foreground)',
  default: 'border-dashed border-(--border-strong) bg-(--surface-bg) text-(--text-muted)',
}

/** Solid status dots (compact rows, icon-disc badges). */
const DOT: Record<TimelineItemState, string> = {
  success: 'bg-(--interactive-primary-bg)',
  active: 'bg-(--surface-bg) ring-[1.5px] ring-inset ring-(--interactive-primary-bg)',
  warning: 'bg-(--warning-solid)',
  error: 'bg-(--danger-solid)',
  default: 'bg-(--surface-bg) ring-1 ring-inset ring-(--border-strong)',
}

function railTone(state: TimelineItemState, variant: TimelineVariant) {
  return state === 'success' && variant !== 'icon' ? 'bg-(--accent-border)' : 'bg-(--border-default)'
}

/**
 * Geometry is derived, not hand-tuned. Everything hangs off the title line height
 * (`--tl-line`, the `leading-5` of the heading) and the marker size (`--tl-marker`):
 * - the marker is centred on the title line and overhangs it by `--tl-overhang` on each side,
 *   without adding height, so every row is exactly as tall as its text;
 * - rows are `--tl-space` (one marker) apart text-to-text; half of it is each row's hover padding;
 * - the rail stops `--tl-gap` (1/6 of the marker) short of both markers;
 * - `--tl-offset` is where the title line starts inside the body (the card's border + padding).
 */
const MARKER: Record<TimelineVariant, string> = {
  default: "1.5rem",
  numbered: "1.5rem",
  icon: "1.75rem",
  compact: "0.5rem",
  card: "1.5rem",
}

function geometry(variant: TimelineVariant): React.CSSProperties {
  return {
    "--tl-line": "1.25rem",
    "--tl-marker": MARKER[variant],
    "--tl-overhang": "calc((var(--tl-marker) - var(--tl-line)) / 2)",
    "--tl-gap": variant === "compact" ? "calc(var(--tl-marker) / 4)" : "calc(var(--tl-marker) / 6)",
    // Rows sit one marker apart (half that between cards, which carry their own padding).
    "--tl-space":
      variant === "compact" ? "calc(var(--tl-line) * 0.4)" : variant === "card" ? "calc(var(--tl-marker) / 2)" : "var(--tl-marker)",
    "--tl-offset": variant === "card" ? "calc(0.75rem + 1px)" : "0px",
  } as React.CSSProperties
}

/** Rail from `--tl-gap` under this marker to `--tl-gap` above the next one (rows are `--tl-space` apart). */
const RAIL_STYLE: React.CSSProperties = {
  top: "calc(var(--tl-offset) + var(--tl-line) + var(--tl-overhang) + var(--tl-gap))",
  bottom: "calc(-1 * (var(--tl-space) + var(--tl-offset) - var(--tl-overhang) - var(--tl-gap)))",
}

function StatusGlyph({ state }: { state: TimelineItemState }) {
  if (state === 'success') return <Check className="size-3.5 stroke-[2.5]" />
  if (state === 'error') return <X className="size-3.5 stroke-[2.5]" />
  if (state === 'warning') return <AlertTriangle className="size-3" />
  if (state === 'active') return <Spinner variant="ring" size="xs" />
  return null
}

function Marker({ item, index, variant }: { item: TimelineItem; index: number; variant: TimelineVariant }) {
  const state = item.state ?? 'default'

  if (item.marker) {
    return (
      <span className="flex size-(--tl-marker) shrink-0 items-center justify-center">
        {item.marker}
      </span>
    )
  }

  if (variant === 'compact') {
    return (
      <span aria-hidden="true" className="relative flex size-5 shrink-0 items-center justify-center">
        {state === 'active' && (
          <span className="absolute size-2 rounded-full bg-(--interactive-primary-bg)/40 motion-safe:animate-ping" />
        )}
        <span className={cn('relative size-2 rounded-full', DOT[state])} />
      </span>
    )
  }

  if (variant === 'icon') {
    return (
      <span
        aria-hidden="true"
        className="relative flex size-(--tl-marker) shrink-0 items-center justify-center rounded-full border border-(--border-default) bg-(--surface-default) text-(--text-soft) [&_svg]:size-3.5"
       
      >
        {item.icon}
        {state !== 'default' && (
          <span className={cn('absolute -right-0.5 -bottom-0.5 size-2.5 rounded-full ring-2 ring-(--surface-bg)', DOT[state])} />
        )}
      </span>
    )
  }

  return (
    <span
      aria-hidden="true"
      className={cn('flex size-(--tl-marker) shrink-0 items-center justify-center rounded-full border', DISC[state])}
     
    >
      {variant === 'numbered' ? (
        <Text as="span" variant="numeric" className="text-[11px] font-semibold leading-none">{index + 1}</Text>
      ) : (
        <StatusGlyph state={state} />
      )}
    </span>
  )
}

function Heading({ item, pending }: { item: TimelineItem; pending: boolean }) {
  return (
    <div className="flex min-w-0 items-baseline justify-between gap-3">
      <Text as="p" className={cn('min-w-0 text-sm font-medium leading-5', pending ? 'text-(--text-soft)' : 'text-(--text-default)')}>
        {item.label}
      </Text>
      {item.time && (
        <Text as="span" className="shrink-0 whitespace-nowrap text-numeric text-xs leading-5 text-(--text-muted)">{item.time}</Text>
      )}
    </div>
  )
}

function Body({ item, variant }: { item: TimelineItem; variant: TimelineVariant }) {
  const state = item.state ?? 'default'
  const pending = state === 'default' && variant !== 'icon'
  const inner = (
    <>
      <Heading item={item} pending={pending} />
      {item.description && (
        <Text as="p" className={cn('mt-0.5 text-sm leading-relaxed', pending ? 'text-(--text-muted)' : 'text-(--text-soft)')}>
          {item.description}
        </Text>
      )}
      {item.content && <div className="mt-2">{item.content}</div>}
    </>
  )

  if (variant === 'card') {
    return (
      <div
        className={cn(
          'min-w-0 flex-1 rounded-lg border bg-(--surface-bg) px-4 py-3',
          state === 'active' ? 'border-(--accent-border)' : 'border-(--border-default)',
        )}
      >
        {inner}
      </div>
    )
  }
  return <div className="min-w-0 flex-1">{inner}</div>
}

function CompactRow({ item, index, last }: { item: TimelineItem; index: number; last: boolean }) {
  const state = item.state ?? 'default'
  return (
    <li
      data-slot="timeline-row"
      className="relative -mx-2 flex items-center gap-3 px-2"
      style={{ paddingBlock: "calc(var(--tl-space) / 2)" }}
    >
      <Text as="span" className="w-16 shrink-0 text-right text-numeric text-xs text-(--text-muted)">{item.time ?? '—'}</Text>
      <span className="relative flex shrink-0 self-stretch items-center">
        <Marker item={item} index={index} variant="compact" />
        {!last && (
          <span
            aria-hidden="true"
            className={cn('absolute left-1/2 w-px -translate-x-1/2', railTone(state, 'compact'))}
            // Dot centre is the row centre; the next dot is one row (line + space) further down.
            style={{
              top: "calc(50% + var(--tl-marker) / 2 + var(--tl-gap))",
              bottom: "calc(-1 * (var(--tl-space) + var(--tl-line) / 2 - var(--tl-marker) / 2 - var(--tl-gap)))",
            }}
          />
        )}
      </span>
      <Text as="span" className={cn('min-w-0 flex-1 truncate text-sm', state === 'default' ? 'text-(--text-muted)' : 'text-(--text-default)')}>
        {item.label}
      </Text>
    </li>
  )
}

function Horizontal({ items, variant, className }: { items: TimelineItem[]; variant: TimelineVariant; className?: string }) {
  return (
    <ol className={cn('flex items-start', className)} style={geometry(variant === 'icon' ? 'icon' : 'default')}>
      {items.map((item, idx) => {
        const state = item.state ?? 'default'
        const prev = idx > 0 ? (items[idx - 1].state ?? 'default') : null
        return (
          <li key={idx} className="flex min-w-0 flex-1 flex-col items-center">
            <div className="flex w-full items-center gap-1.5">
              <span className={cn('h-px flex-1', idx === 0 ? 'bg-transparent' : railTone(prev ?? 'default', variant))} />
              <Marker item={item} index={idx} variant={variant === 'compact' || variant === 'card' ? 'default' : variant} />
              <span className={cn('h-px flex-1', idx === items.length - 1 ? 'bg-transparent' : railTone(state, variant))} />
            </div>
            <div className="mt-3 flex max-w-full flex-col items-center gap-0.5 px-2 text-center">
              <Text as="p" className={cn('text-sm font-medium leading-5', state === 'default' ? 'text-(--text-soft)' : 'text-(--text-default)')}>
                {item.label}
              </Text>
              {item.time && <Text as="span" className="text-numeric text-xs text-(--text-muted)">{item.time}</Text>}
              {item.description && <Text as="p" className="text-xs leading-relaxed text-(--text-soft)">{item.description}</Text>}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

export function Timeline({ items, variant = 'default', direction = 'vertical', className }: TimelineProps) {
  if (direction === 'horizontal') return <Horizontal items={items} variant={variant} className={className} />

  if (variant === 'compact') {
    return (
      <div className={cn("relative isolate", className)} style={geometry("compact")}>
        <SlidingHighlight items="[data-slot=timeline-row]" className="rounded-xs bg-(--surface-hover)" />
        <ol className="flex flex-col">
          {items.map((item, idx) => (
            <CompactRow key={idx} item={item} index={idx} last={idx === items.length - 1} />
          ))}
        </ol>
      </div>
    )
  }

  // Every variant but `card` (whose cards carry their own surface) gets the gliding row hover.
  const hover = variant !== 'card'

  const list = (
    <ol className={cn('flex flex-col', !hover && className)} style={hover ? undefined : geometry(variant)}>
      {items.map((item, idx) => {
        const last = idx === items.length - 1
        return (
          <li
            key={idx}
            data-slot={hover ? 'timeline-row' : undefined}
            className={cn('relative flex gap-3', hover && '-mx-2 px-2')}
            style={{ paddingBlock: "calc(var(--tl-space) / 2)" }}
          >
            <div className="relative flex w-7 shrink-0 flex-col items-center" style={{ paddingTop: "var(--tl-offset)" }}>
              {/* Centred on the title line; the overhang takes no layout space. */}
              <span className="flex" style={{ marginBlock: "calc(-1 * var(--tl-overhang))" }}>
                <Marker item={item} index={idx} variant={variant} />
              </span>
              {!last && (
                <span
                  aria-hidden="true"
                  className={cn('absolute left-1/2 w-px -translate-x-1/2', railTone(item.state ?? 'default', variant))}
                  style={RAIL_STYLE}
                />
              )}
            </div>
            <Body item={item} variant={variant} />
          </li>
        )
      })}
    </ol>
  )

  if (!hover) return list
  return (
    <div className={cn('relative isolate', className)} style={geometry(variant)}>
      <SlidingHighlight items="[data-slot=timeline-row]" className="rounded-md bg-(--surface-hover)" />
      {list}
    </div>
  )
}
