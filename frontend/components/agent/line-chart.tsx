'use client'

import { useId, useMemo, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { Text } from '@/components/ui'
import { formatNumber } from '@/lib/formatters'

export interface LineSeries {
  name: string
  /** A point without a value is a gap in the line, never a 0. */
  values: readonly (number | null | undefined)[]
  /** CSS colour. */
  color: string
  /** Fills the room under the line. */
  area?: boolean
}

export interface LineChartProps {
  /** Label of each point, shown at the ends and under the pointer. */
  x: readonly string[]
  series: readonly LineSeries[]
  /** Unit of every series. */
  unit?: string
  label: string
}

const W = 100
const H = 40

const isValue = (value: number | null | undefined): value is number => typeof value === 'number' && Number.isFinite(value)

/** Round values that span the data: 0 and a top for power, or the nearest steps around a range far from 0. */
function scale(series: readonly LineSeries[]): { low: number; high: number; ticks: number[]; digits: number } {
  let min = Infinity
  let max = -Infinity
  for (const { values } of series) {
    for (const value of values) {
      if (!isValue(value)) continue
      min = Math.min(min, value)
      max = Math.max(max, value)
    }
  }
  if (!(max >= min)) return { low: 0, high: 1, ticks: [], digits: 0 }
  if (min > 0 && min < max * 0.6) min = 0
  const rough = (max - min || Math.abs(max) || 1) / 2
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].find(factor => factor * power >= rough * 0.75)! * power
  const low = Math.floor(min / step) * step
  const high = Math.max(Math.ceil(max / step - 1e-9) * step, low + step)
  const ticks = Array.from({ length: Math.round((high - low) / step) + 1 }, (_, i) => low + i * step)
  // 2.5 needs one decimal more than 2 or 5.
  const digits = Math.max(0, (step / power === 2.5 ? 1 : 0) - Math.floor(Math.log10(step) + 1e-9))
  return { low, high, ticks, digits }
}

/** The stretches of a line between its gaps. */
function stretches(values: LineSeries['values'], x: (i: number) => string, y: (value: number) => number) {
  const runs: { from: string; to: string; points: string }[] = []
  let open = false
  values.forEach((value, i) => {
    if (!isValue(value)) {
      open = false
      return
    }
    const point = `${x(i)} ${y(value).toFixed(2)}`
    const last = runs.at(-1)
    if (open && last) {
      last.points += `L${point}`
      last.to = x(i)
      // A value between two gaps is a line to itself, which the round cap turns into a dot.
    } else runs.push({ from: x(i), to: x(i), points: `${point}L${point}` })
    open = true
  })
  return runs
}

/** Lines over one axis, drawn once from left to right. The pointer or the arrow keys read every series at one point. */
export function LineChart({ x, series, unit, label }: LineChartProps) {
  const gradient = useId()
  const [at, setAt] = useState<number | null>(null)
  const last = x.length - 1
  const { paths, grid, floor, valueDigits } = useMemo(() => {
    const { low, high, ticks, digits } = scale(series)
    const y = (value: number) => H - ((value - low) / (high - low)) * H
    const x = (i: number) => ((i / Math.max(1, last)) * W).toFixed(2)
    return {
      paths: series.map(line => stretches(line.values, x, y)),
      grid: ticks.map(value => ({ label: formatNumber(value, digits), top: (y(value) / H) * 100 })),
      // One decimal finer than the axis.
      valueDigits: digits + 1,
      // An area stands on 0 where the axis has one.
      floor: y(Math.min(high, Math.max(low, 0))).toFixed(2),
    }
  }, [series, last])

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const share = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width))
    setAt(Math.round(share * last))
  }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const from = at ?? 0
    const to = { ArrowLeft: from - 1, ArrowRight: from + 1, Home: 0, End: last }[event.key]
    if (to === undefined) return
    event.preventDefault()
    setAt(Math.min(last, Math.max(0, to)))
  }

  const read = at ?? 0
  const reading = `${x[read]}: ${series.map(line => `${line.name} ${formatNumber(line.values[read], valueDigits)}`).join(', ')}${unit ? ` ${unit}` : ''}`

  return (
    <figure className="flex flex-col gap-2">
      <figcaption className="flex min-h-4 flex-wrap items-center gap-x-3 gap-y-1">
        {series.map(line => (
          <Text key={line.name} as="span" size="xs" tone="soft" className="flex items-center gap-1.5 whitespace-nowrap">
            <span aria-hidden="true" className="h-0.5 w-3 rounded-full" style={{ background: line.color }} />
            {line.name}
          </Text>
        ))}
      </figcaption>
      <div
        role="slider"
        tabIndex={0}
        aria-label={`${label}, ${x[0]} to ${x[last]}`}
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={read}
        aria-valuetext={reading}
        // Each value stands on its line, so the highest one needs room above the chart.
        className="touch-pan-y rounded-sm pt-3 outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-4 focus-visible:ring-offset-(--surface-bg)"
        onPointerMove={onPointerMove}
        onPointerLeave={() => setAt(null)}
        onPointerCancel={() => setAt(null)}
        onKeyDown={onKeyDown}
        onBlur={() => setAt(null)}
      >
        <div className="relative h-32">
          {grid.map(({ label: value, top }, i) => (
            <div key={value} aria-hidden="true" className="absolute inset-x-0 border-t border-(--border-subtle)" style={{ top: `${top}%` }}>
              <Text as="span" size="xs" tone="muted" className="absolute bottom-0.5 left-0 leading-none tabular-nums">
                {value}
                {i === grid.length - 1 && unit && ` ${unit}`}
              </Text>
            </div>
          ))}
          <svg
            viewBox={`0 0 ${W} ${H}`}
            preserveAspectRatio="none"
            fill="none"
            strokeWidth="1.5"
            strokeLinejoin="round"
            strokeLinecap="round"
            aria-hidden="true"
            className="agent-wipe absolute inset-0 size-full overflow-visible"
          >
            <defs>
              {series.map((line, i) => (
                <linearGradient key={line.name} id={`${gradient}${i}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor={line.color} stopOpacity="0.28" />
                  <stop offset="1" stopColor={line.color} stopOpacity="0" />
                </linearGradient>
              ))}
            </defs>
            {series.map(
              (line, i) =>
                line.area && (
                  <path
                    key={line.name}
                    d={paths[i]!.map(run => `M${run.from} ${floor}L${run.points}L${run.to} ${floor}Z`).join('')}
                    fill={`url(#${gradient}${i})`}
                  />
                ),
            )}
            {series.map((line, i) => (
              <path key={line.name} d={paths[i]!.map(run => `M${run.points}`).join('')} stroke={line.color} vectorEffect="non-scaling-stroke" />
            ))}
          </svg>
          {at !== null && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 w-px bg-(--border-strong)"
              style={{ left: `${(at / Math.max(1, last)) * 100}%` }}
            />
          )}
        </div>
      </div>
      <Text as="div" size="xs" tone="muted" className="flex h-4 items-center justify-between tabular-nums">
        {at !== null ? (
          <>
            <span>{x[at]}</span>
            <span className="flex items-center gap-3">
              {series.map(line => (
                <span key={line.name} className="flex items-center gap-1.5">
                  <span aria-hidden="true" className="h-0.5 w-3 rounded-full" style={{ background: line.color }} />
                  <Text as="span" size="xs" weight="medium">
                    {formatNumber(line.values[at], valueDigits)}
                  </Text>
                </span>
              ))}
            </span>
          </>
        ) : (
          <>
            <span>{x[0]}</span>
            <span>{x[last]}</span>
          </>
        )}
      </Text>
    </figure>
  )
}
