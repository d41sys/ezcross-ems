import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { HourlyDispatchChart } from '@/components/charts/hourly-dispatch-chart'
import type { ComparisonDispatch } from '@/lib/api'

// jsdom's IntersectionObserver never reports "in view", so render the value directly.
vi.mock('@/components/motion', () => ({
  AnimatedNumber: ({ value, format }: { value: number; format: (n: number) => string }) => (
    <span>{format(value)}</span>
  ),
}))

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: ({
    option,
    onChartReady,
  }: {
    option: unknown
    onChartReady?: (chart: unknown) => void
  }) => {
    const mockChart = {
      setOption: vi.fn(),
      convertToPixel: vi.fn((finder: { yAxisIndex?: number }, value: number) =>
        finder.yAxisIndex == null ? value * 100 : value * 10,
      ),
      convertFromPixel: vi.fn((finder: { xAxisIndex?: number }, value: number) =>
        finder.xAxisIndex == null ? value : value / 100,
      ),
      containPixel: vi.fn(() => true),
      getZr: () => ({ on: vi.fn() }),
      getHeight: vi.fn(() => 240),
      getDom: vi.fn(() => document.createElement('div')),
      isDisposed: vi.fn(() => false),
      on: vi.fn(),
      off: vi.fn(),
    }
    onChartReady?.(mockChart)
    return <div data-testid="echarts" data-option={JSON.stringify(option)} />
  },
}))

function createMockDispatch(): ComparisonDispatch {
  const timestamps = Array.from({ length: 336 }, (_, i) => {
    const d = new Date(Date.UTC(2024, 0, 1, i))
    return d.toISOString()
  })

  // 168 hours of week 0, 168 hours of week 1
  const createSeries = (base: number) => Array.from({ length: 336 }, (_, i) => base + (i % 10))
  // Backend dispatch SoC is stored energy in kWh; with a 200 kWh battery this spans 40–138 kWh (20–69 %).
  const createSocKwh = () => Array.from({ length: 336 }, (_, i) => 40 + (i % 50) * 2)

  return {
    timestamps,
    rule_based: {
      demand: createSeries(10),
      pv: createSeries(5),
      grid_import: createSeries(6),
      grid_export: createSeries(2),
      soc: createSocKwh(),
    },
    milp: {
      grid_import: createSeries(4),
      grid_export: createSeries(3),
      soc: createSocKwh(),
    },
    mpc: {
      grid_import: createSeries(5),
      grid_export: createSeries(1),
      soc: createSocKwh(),
    },
  }
}

describe('HourlyDispatchChart', () => {
  it('renders the three panels with proper titles and legends', () => {
    const dispatch = createMockDispatch()
    render(
      <HourlyDispatchChart
        dispatch={dispatch}
        batteryCapacityKwh={200}
        socMinPct={20}
        socMaxPct={90}
      />,
    )

    // Grid import and export share one net panel.
    expect(screen.getByRole('heading', { name: 'Demand and PV' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Grid' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Battery SoC' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Grid Export' })).toBeNull()

    // Legend toggle buttons
    expect(screen.getByRole('button', { name: 'Toggle Demand visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle PV visibility' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Toggle Rule-based visibility' })).toHaveLength(2)
    expect(screen.getAllByRole('button', { name: 'Toggle MILP visibility' })).toHaveLength(2)
    expect(screen.getAllByRole('button', { name: 'Toggle MPC visibility' })).toHaveLength(2)
  })

  it('shows one day in every panel and steps them together', () => {
    const dispatch = createMockDispatch()
    render(
      <HourlyDispatchChart
        dispatch={dispatch}
        batteryCapacityKwh={200}
        socMinPct={20}
        socMaxPct={90}
      />,
    )

    const firstValues = () =>
      screen.getAllByTestId('echarts').map((element) => {
        const option = JSON.parse(element.getAttribute('data-option') ?? '{}')
        return { max: option.xAxis.max, first: option.series[0].data[0][1] }
      })

    // Day 1: 24 hourly samples; demand starts at 10 + (0 % 10).
    expect(firstValues()).toHaveLength(3)
    expect(firstValues().every((panel) => panel.max === 23)).toBe(true)
    expect(firstValues()[0].first).toBe(10)

    // One shared navigator moves every panel to day 2: demand starts at 10 + (24 % 10) = 14.
    expect(screen.getAllByRole('button', { name: 'Next day' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Next day' }))
    expect(firstValues()[0].first).toBe(14)
    // Grid panel, rule-based net: import 6 + (24 % 10) − export 2 + (24 % 10) = 4.
    expect(firstValues()[1].first).toBe(4)
  })

  it('passes expected series colors and dashed styles', () => {
    const dispatch = createMockDispatch()
    render(
      <HourlyDispatchChart
        dispatch={dispatch}
        batteryCapacityKwh={200}
        socMinPct={20}
        socMaxPct={90}
      />,
    )

    const chartElements = screen.getAllByTestId('echarts')

    // Demand and PV panel
    const demandPvOption = JSON.parse(chartElements[0].getAttribute('data-option') ?? '{}')
    const demandSeries = demandPvOption.series.find((s: { name: string }) => s.name === 'Demand')
    const pvSeries = demandPvOption.series.find((s: { name: string }) => s.name === 'PV')
    expect(demandSeries.lineStyle.color).toBe('var(--series-load)')
    expect(demandSeries.areaStyle).toBeDefined()
    expect(pvSeries.lineStyle.color).toBe('var(--series-pv)')
    expect(pvSeries.areaStyle).toBeDefined()

    // Grid panel
    const gridOption = JSON.parse(chartElements[1].getAttribute('data-option') ?? '{}')
    const gridRule = gridOption.series.find((s: { name: string }) => s.name === 'Rule-based')
    const gridMilp = gridOption.series.find((s: { name: string }) => s.name === 'MILP')
    const gridMpc = gridOption.series.find((s: { name: string }) => s.name === 'MPC')
    expect(gridRule.lineStyle.color).toBe('var(--series-cat-1)')
    expect(gridMilp.lineStyle.color).toBe('var(--series-cat-2)')
    expect(gridMilp.lineStyle.type).toBe('dashed')
    expect(gridMpc.lineStyle.color).toBe('var(--series-cat-3)')
    expect(gridRule.areaStyle).toBeUndefined()
    expect(gridMilp.areaStyle).toBeUndefined()
    expect(gridMpc.areaStyle).toBeUndefined()
  })
  it('plots SoC as percent of the battery capacity and draws the SoC limits', () => {
    const dispatch = createMockDispatch()
    render(
      <HourlyDispatchChart
        dispatch={dispatch}
        batteryCapacityKwh={200}
        socMinPct={20}
        socMaxPct={90}
      />,
    )

    const chartElements = screen.getAllByTestId('echarts')
    const socOption = JSON.parse(chartElements[2].getAttribute('data-option') ?? '{}')

    const ruleSocSeries = socOption.series.find((s: { name: string }) => s.name === 'Rule-based')
    const ys = ruleSocSeries.data.map((point: [number, number | null]) => point[1]).filter((y: number | null) => y != null)
    // 40 kWh of 200 kWh is 20 %; the week never leaves the 20–69 % band the kWh data spans.
    expect(ys[0]).toBeCloseTo(20, 1)
    expect(Math.min(...ys)).toBeGreaterThanOrEqual(20)
    expect(Math.max(...ys)).toBeLessThanOrEqual(69)

    // Mark lines for SoC limits should be configured on the carrier reference series
    const refSeries = socOption.series.find((s: { id: string }) => s.id === 'energy-reference-state')
    expect(refSeries).toBeDefined()
    const markLineData = refSeries.markLine?.data ?? []
    expect(markLineData).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ yAxis: 20 }),
        expect.objectContaining({ yAxis: 90 }),
      ]),
    )
  })
})
