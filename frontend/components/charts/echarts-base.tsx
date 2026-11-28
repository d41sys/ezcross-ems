'use client'

import { useEffect, useRef } from 'react'
import * as echarts from 'echarts'
import type { EChartsOption } from 'echarts'
import type { CSSProperties } from 'react'

import { registerDigiresTheme } from '@/lib/echarts-theme'
import { useChartTheme } from '@/hooks/use-chart-theme'

interface EChartsBaseProps {
  option: EChartsOption
  height?: number | string
  style?: CSSProperties
  className?: string
  loading?: boolean
  onEvents?: Record<string, (params: unknown) => void>
  onChartReady?: (chart: echarts.ECharts) => void
}

export function EChartsBase({
  option,
  height = 300,
  style,
  className,
  loading = false,
  onEvents,
  onChartReady,
}: EChartsBaseProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const chartRef     = useRef<echarts.ECharts | null>(null)

  // Keep a ref to onEvents so event wrappers bound at init time always
  // call the latest handler without needing to rebind on every render.
  const onEventsRef = useRef(onEvents)
  const onChartReadyRef = useRef(onChartReady)

  useEffect(() => {
    onEventsRef.current = onEvents
  }, [onEvents])

  useEffect(() => {
    onChartReadyRef.current = onChartReady
  }, [onChartReady])

  // Theme follows the DS tokens: a palette change (theme class flip) re-inits
  // the chart with the freshly registered theme and replays the latest option.
  const chartTheme = useChartTheme()
  const optionRef = useRef(option)
  useEffect(() => {
    optionRef.current = option
  }, [option])

  // ── Init / destroy ─────────────────────────────────────────────────────────
  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    let resizeTimer: ReturnType<typeof setTimeout>
    let resizeFrame = 0

    const chart = echarts.init(container, registerDigiresTheme(chartTheme), { renderer: 'canvas' })
    chartRef.current = chart
    chart.setOption(optionRef.current, { notMerge: true, lazyUpdate: false })

    // Stable event wrappers — read from ref so handlers are always current
    // even if the caller recreates the onEvents object on every render.
    const events = Object.keys(onEventsRef.current ?? {})
    for (const evt of events) {
      chart.on(evt, (params: unknown) => {
        onEventsRef.current?.[evt]?.(params)
      })
    }

    const observer = new ResizeObserver(() => {
      // Debounce: scroll-driven layout can fire ResizeObserver dozens of
      // times per second. Each chart.resize() recomputes layout for every
      // series, so collapse the burst into a single trailing rAF call.
      clearTimeout(resizeTimer)
      resizeTimer = setTimeout(() => {
        cancelAnimationFrame(resizeFrame)
        resizeFrame = requestAnimationFrame(() => chartRef.current?.resize())
      }, 120)
    })
    observer.observe(container)

    // Notify parent that chart is ready
    onChartReadyRef.current?.(chart)

    return () => {
      clearTimeout(resizeTimer)
      cancelAnimationFrame(resizeFrame)
      observer.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [chartTheme])

  // ── Sync option ─────────────────────────────────────────────────────────────
  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    chart.setOption(option, {
      notMerge: true,
      lazyUpdate: false,
    })
  }, [option])

  // ── Sync loading ────────────────────────────────────────────────────────────
  useEffect(() => {
    const chart = chartRef.current as Partial<echarts.ECharts> | null
    if (!chart) return
    if (loading) chart.showLoading?.()
    else chart.hideLoading?.()
  }, [loading])

  return (
    <div
      ref={containerRef}
      style={{ width: '100%', height, overflow: 'hidden', position: 'relative', zIndex: 0, ...style }}
      className={className}
    />
  )
}
