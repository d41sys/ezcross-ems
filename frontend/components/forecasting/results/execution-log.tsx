'use client'

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, Copy, ScrollText } from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CodeBlock,
  Collapse,
  Spinner,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import { cn } from '@/lib/utils'

type LogLevel = 'error' | 'warn' | 'success' | 'info'

export interface ParsedLogLine {
  time: string | null
  level: LogLevel
  message: string
}

const TIME_PREFIX = /^\[?(\d{4}-\d{2}-\d{2}[T ])?(\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\]?\s*/
const LEVEL_PREFIX = /^\[?(ERROR|ERR|CRITICAL|FATAL|WARNING|WARN|INFO|DEBUG|SUCCESS|OK)\]?[:\s-]+/i

/** Split one worker log line ("[23:30:05] ERROR: …") into time, level and message. */
export function parseLogLine(line: string): ParsedLogLine {
  let rest = line.trim()
  let time: string | null = null
  const timeMatch = rest.match(TIME_PREFIX)
  if (timeMatch && timeMatch[0].length > 0) {
    time = timeMatch[2]
    rest = rest.slice(timeMatch[0].length)
  }
  let level: LogLevel | null = null
  const levelMatch = rest.match(LEVEL_PREFIX)
  if (levelMatch) {
    const tag = levelMatch[1].toUpperCase()
    level = tag.startsWith('ERR') || tag === 'CRITICAL' || tag === 'FATAL'
      ? 'error'
      : tag.startsWith('WARN')
        ? 'warn'
        : tag === 'SUCCESS' || tag === 'OK'
          ? 'success'
          : 'info'
    rest = rest.slice(levelMatch[0].length)
  }
  if (!level) {
    level = /\b(error|failed|failure|exception|traceback|not found)\b/i.test(rest)
      ? 'error'
      : /\b(warn(ing)?|fallback|retry(ing)?|skipp(ed|ing)|deprecated)\b/i.test(rest)
        ? 'warn'
        : /\b(done|completed?|finished|succeeded|saved)\b|✓/i.test(rest)
          ? 'success'
          : 'info'
  }
  return { time, level, message: rest }
}

const LEVEL_LABEL: Record<LogLevel, string> = { error: 'ERR', warn: 'WRN', success: 'OK', info: 'INF' }
const LEVEL_CLASS: Record<LogLevel, string> = {
  error: 'text-(--danger-foreground)',
  warn: 'text-(--warning-foreground)',
  success: 'text-(--success-foreground)',
  info: 'text-(--text-muted)',
}

export interface ExecutionLogProps {
  logs: string[]
  /** The run is still producing events: shows a live marker, a cursor and the waiting state. */
  live?: boolean
  title?: string
  /** Empty-state copy; defaults depend on `live`. */
  emptyMessage?: ReactNode
  /** The worker's raw result payload (pretty JSON); adds an "Output" view next to the events. */
  rawOutput?: string
  className?: string
  /** Body size (Tailwind classes); the body grows with the log up to this cap, then scrolls. */
  bodyClassName?: string
}

/** Worker log as ruled rows (line number, time, level, message) with sticky auto-scroll and copy. */
export function ExecutionLog({
  logs,
  live = false,
  title = 'Execution log',
  emptyMessage,
  rawOutput,
  className,
  bodyClassName = 'max-h-80',
}: ExecutionLogProps) {
  const bodyRef = useRef<HTMLDivElement>(null)
  // Follow new lines only while the reader is at the bottom; scrolling up pauses it.
  const followRef = useRef(true)
  const [copied, setCopied] = useState(false)
  const [view, setView] = useState<'events' | 'output'>('events')
  const showOutput = view === 'output' && !!rawOutput

  useEffect(() => {
    const el = bodyRef.current
    if (el && followRef.current) el.scrollTop = el.scrollHeight
  }, [logs.length])

  const handleScroll = useCallback(() => {
    const el = bodyRef.current
    if (el) followRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24
  }, [])

  const handleCopy = useCallback(() => {
    void navigator.clipboard?.writeText(showOutput ? (rawOutput ?? '') : logs.join('\n')).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    })
  }, [logs, rawOutput, showOutput])

  const count = logs.length
  const gutter = String(Math.max(count, 1)).length

  return (
    <Card className={cn('flex min-h-0 w-full flex-col', className)}>
      <CardHeader
        className="items-center pb-3"
        action={
          <div className="flex items-center gap-1.5">
            {live && <Badge status="running" size="sm">Live</Badge>}
            {rawOutput ? (
              <ToggleGroup
                type="single"
                size="sm"
                value={view}
                onValueChange={(next) => next && setView(next as 'events' | 'output')}
                aria-label="Log view"
              >
                <ToggleGroupItem value="events">
                  Events <Text as="span" size="xs" tone="muted" className="tabular-nums">{count}</Text>
                </ToggleGroupItem>
                <ToggleGroupItem value="output">Output</ToggleGroupItem>
              </ToggleGroup>
            ) : (
              <Badge size="sm">{count} {count === 1 ? 'event' : 'events'}</Badge>
            )}
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={handleCopy}
              disabled={showOutput ? false : count === 0}
              aria-label={copied ? 'Copied' : showOutput ? 'Copy output' : 'Copy log'}
            >
              {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
            </Button>
          </div>
        }
      >
        <CardTitle className="flex items-center gap-2">
          <ScrollText className="size-4 text-(--text-muted)" aria-hidden="true" />
          {title}
        </CardTitle>
      </CardHeader>
      {/* Events and Output swap with the DS Collapse: one closes while the other opens, so the card
          eases between the two heights instead of jumping. */}
      <CardContent className="flex min-h-0 flex-1 flex-col">
        {rawOutput ? (
          <Collapse open={showOutput} lazy>
            <CodeBlock language="json" code={rawOutput} copyable={false} bodyClassName={bodyClassName} />
          </Collapse>
        ) : null}
        <Collapse open={!showOutput}>
          <div
            ref={bodyRef}
            onScroll={handleScroll}
            role="log"
            aria-live="polite"
            aria-label={title}
            className={cn(
              'min-h-24 flex-1 overflow-y-auto overscroll-contain border-y border-(--border-subtle)',
              bodyClassName,
            )}
          >
            {count === 0 ? (
              <div className="flex h-full min-h-24 flex-col items-center justify-center gap-2 p-4 text-center">
                {live ? (
                  <Spinner variant="ring" size="sm" className="text-(--text-muted)" ariaLabel="Waiting for log events" />
                ) : (
                  <ScrollText className="size-5 text-(--text-muted)" aria-hidden="true" />
                )}
                <Text as="span" size="xs" tone="muted" className="max-w-sm">
                  {emptyMessage ??
                    (live
                      ? 'Waiting for the worker to pick up this run — events stream in here as soon as it starts.'
                      : 'No log events were recorded for this run.')}
                </Text>
              </div>
            ) : (
              <ol className="flex flex-col divide-y divide-(--border-subtle)">
                {logs.map((line, index) => {
                  const { time, level, message } = parseLogLine(line)
                  return (
                    <li
                      key={`${index}-${line}`}
                      className={cn(
                        // On a phone the message goes under its number, time and level instead of into what is left beside them.
                        'flex items-baseline gap-x-3 gap-y-0.5 px-3 py-1.5 max-sm:flex-wrap',
                        level === 'error' && 'bg-(--danger-surface)',
                      )}
                    >
                      <Text
                        as="span"
                        mono
                        size="xs"
                        aria-hidden="true"
                        className="shrink-0 select-none text-right text-(--text-muted) opacity-70"
                        style={{ minWidth: `${gutter}ch` }}
                      >
                        {index + 1}
                      </Text>
                      {time && (
                        <Text as="span" mono size="xs" tone="muted" className="shrink-0">
                          {time}
                        </Text>
                      )}
                      <Text as="span" mono size="xs" weight="semibold" className={cn('w-7 shrink-0', LEVEL_CLASS[level])}>
                        {LEVEL_LABEL[level]}
                      </Text>
                      <Text
                        as="span"
                        mono
                        size="xs"
                        className={cn('min-w-0 flex-1 break-words max-sm:basis-full', level === 'error' ? 'text-(--danger-foreground)' : 'text-(--text-default)')}
                      >
                        {message}
                      </Text>
                    </li>
                  )
                })}
                {live && (
                  <li className="flex items-center gap-3 px-3 py-1.5" aria-hidden="true">
                    <Text as="span" mono size="xs" className="shrink-0 select-none text-(--text-muted)" style={{ minWidth: `${gutter}ch` }}>
                      ›
                    </Text>
                    <div className="h-3.5 w-1.5 animate-pulse bg-(--text-muted) motion-reduce:animate-none" />
                  </li>
                )}
              </ol>
            )}
          </div>
        </Collapse>
      </CardContent>
    </Card>
  )
}
