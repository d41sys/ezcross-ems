'use client'

import { useEffect, useState } from 'react'
import { Check, ChevronDown, TriangleAlert } from '@/components/ui/solar-icons'
import { Button, Collapse, Spinner, Stack, Text } from '@/components/ui'
import type { ForecastDataCrawl, WeatherModel } from '@/lib/api/forecast-tasks'
import { cn } from '@/lib/utils'
import { WEATHER_MODELS } from './forecast-options'

/** One crawl as the card shows it: what was asked, when, and what came back (or why it failed). */
export interface CovariateCrawlState {
  status: 'crawling' | 'done' | 'failed'
  model: WeatherModel
  horizonHours: number
  features: string[]
  startedAt: string
  finishedAt: string | null
  result: ForecastDataCrawl | null
  error: string | null
}

export interface CrawlLogLine {
  time: string
  level: 'info' | 'ok' | 'warn' | 'error'
  text: string
}

const clock = (iso: string | null) => (iso ? new Date(iso).toTimeString().slice(0, 8) : '')
const num = (v: number | null) => (v == null ? '—' : Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1))
const stamp = (t: string | null) => (t ? t.replace('T', ' ') : '—')
const modelName = (id: WeatherModel) => WEATHER_MODELS.find((m) => m.id === id)?.label ?? id

/** The terminal lines for a crawl: start, features requested, data received, per-feature summary. */
function crawlLogLines(crawl: CovariateCrawlState): CrawlLogLine[] {
  const start = clock(crawl.startedAt)
  const end = clock(crawl.finishedAt)
  const lines: CrawlLogLine[] = [
    { time: start, level: 'info', text: `Start crawling Open-Meteo · ${modelName(crawl.model)} (${crawl.model}) · next ${crawl.horizonHours} h` },
    { time: start, level: 'info', text: `Features to crawl: ${crawl.features.join(', ')}` },
  ]
  if (crawl.status === 'failed') {
    lines.push({ time: end, level: 'error', text: `Crawl failed: ${crawl.error ?? 'no answer from the provider'}` })
    return lines
  }
  const r = crawl.result
  if (!r) return lines
  if (r.latitude != null && r.longitude != null) {
    lines.push({ time: end, level: 'info', text: `Site ${r.latitude.toFixed(4)}, ${r.longitude.toFixed(4)}` })
  }
  lines.push({ time: end, level: 'ok', text: `Data: ${r.rows} hourly rows · ${stamp(r.start)} → ${stamp(r.end)} UTC` })
  const width = Math.max(0, ...r.summary.map((s) => s.feature.length))
  for (const s of r.summary) {
    lines.push({ time: end, level: 'info', text: `  ${s.feature.padEnd(width)}  min ${num(s.min)}  mean ${num(s.mean)}  max ${num(s.max)}` })
  }
  if (r.unsupported_features.length > 0) {
    lines.push({ time: end, level: 'warn', text: `Not forecast by the provider: ${r.unsupported_features.join(', ')}` })
  }
  lines.push({
    time: end,
    level: r.covered ? 'ok' : 'warn',
    text: r.covered
      ? `Summary: ${r.available_features.length} features cover the ${r.horizon_hours} h horizon · valid through ${stamp(r.valid_through)} UTC`
      : `Summary: ${r.available_features.length} features, but the data stops at ${stamp(r.valid_through)} UTC, short of the ${r.horizon_hours} h horizon`,
  })
  return lines
}

const LEVEL_TONE: Record<CrawlLogLine['level'], string> = {
  info: 'text-(--text-soft)',
  ok: 'text-(--success-foreground)',
  warn: 'text-(--warning-foreground)',
  error: 'text-(--danger-foreground)',
}

/** How long a finished crawl stays open before folding to its one-line summary. */
const FOLD_AFTER_MS = 1600

/**
 * The forecast-data crawl as a card: a matrix spinner while it runs over a terminal-style log (start,
 * features, data, summary). When it finishes it folds to one line that opens the log again.
 */
export function CovariateCrawl({ crawl }: { crawl: CovariateCrawlState }) {
  // A crawl that finishes while on screen stays open for a moment; one loaded with the task starts folded.
  const [open, setOpen] = useState(crawl.status !== 'done')
  const [seenStatus, setSeenStatus] = useState(crawl.status)
  if (crawl.status !== seenStatus) {
    setSeenStatus(crawl.status)
    if (crawl.status !== 'done') setOpen(true)
  }
  useEffect(() => {
    if (crawl.status !== 'done' || seenStatus !== 'done') return
    const fold = window.setTimeout(() => setOpen(false), FOLD_AFTER_MS)
    return () => window.clearTimeout(fold)
  }, [crawl.status, seenStatus, crawl.finishedAt])

  const lines = crawlLogLines(crawl)
  const r = crawl.result
  const crawling = crawl.status === 'crawling'

  return (
    <div role="group" className="overflow-hidden border-y border-(--border-subtle)" aria-label="Forecast-data crawl">
      <Button
        type="button"
        variant="ghost"
        className="h-auto w-full justify-start gap-3 rounded-none px-4 py-3 text-left active:scale-100"
        onClick={() => !crawling && setOpen((v) => !v)}
        aria-expanded={open}
      >
        <ChevronDown
          className={cn('size-4 shrink-0 text-(--text-muted) transition-transform duration-200', open && 'rotate-180')}
          aria-hidden="true"
        />
        <Stack gap={0} className="min-w-0 flex-1">
          <Text as="span" size="sm" weight="medium" truncate>
            {crawling
              ? `Crawling ${modelName(crawl.model)} forecast…`
              : crawl.status === 'failed'
                ? 'Crawl failed'
                : `Crawled ${r?.available_features.length ?? 0} features from ${modelName(crawl.model)}`}
          </Text>
          <Text as="span" size="xs" tone="muted" weight="normal" truncate>
            {crawling
              ? `${crawl.features.length} features · next ${crawl.horizonHours} h`
              : crawl.status === 'failed'
                ? (crawl.error ?? 'No answer from the provider')
                : `${r?.rows ?? 0} hourly rows · valid through ${stamp(r?.valid_through ?? null)} UTC`}
          </Text>
        </Stack>
        {crawling ? (
          <Spinner variant="matrix" size="sm" ariaLabel="Crawling" />
        ) : crawl.status === 'failed' ? (
          <TriangleAlert className="size-4 shrink-0 text-(--danger-foreground)" aria-hidden="true" />
        ) : (
          <Check className="size-4 shrink-0 text-(--success-foreground)" aria-hidden="true" />
        )}
      </Button>
      <Collapse open={open}>
        <ol
          aria-label="Crawl log"
          aria-live="polite"
          className="m-0 list-none border-t border-(--border-subtle) bg-(--surface-subtle) px-4 py-3 font-mono text-xs leading-relaxed"
        >
          {lines.map((line, i) => (
            <li key={i} className="flex gap-3">
              <span className="shrink-0 text-(--text-muted) tabular-nums">{line.time}</span>
              <span className={cn('min-w-0 whitespace-pre-wrap break-words', LEVEL_TONE[line.level])}>{line.text}</span>
            </li>
          ))}
          {crawling && (
            <li className="flex gap-3">
              <span className="shrink-0 text-(--text-muted) tabular-nums">{clock(crawl.startedAt)}</span>
              <span className="text-(--text-soft)">Waiting for Open-Meteo…</span>
            </li>
          )}
        </ol>
      </Collapse>
    </div>
  )
}
