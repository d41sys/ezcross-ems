import React from 'react'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EnergyTimeSeriesLink } from '@/components/charts/energy-time-series-link'

type ZrHandler = (event: { offsetX: number; offsetY: number }) => void

type MockChart = {
  setOption: (...args: unknown[]) => unknown
  convertToPixel: (finder: { yAxisIndex?: number }, value: number) => number
  convertFromPixel: (finder: { xAxisIndex?: number }, value: number) => number
  containPixel: (finder: string, point: [number, number]) => boolean
  getZr: () => { on: (event: string, handler: ZrHandler) => void }
  getHeight: () => number
  getDom: () => HTMLElement
  isDisposed: () => boolean
}
let zrHandlers: Record<string, ZrHandler> = {}
let pointerInGrid = true
let latestChart: MockChart | null = null
let latestOption: unknown = null
let zoomLastChart: ((event: unknown) => void) | undefined
vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: ({
    option,
    onChartReady,
    onEvents,
  }: {
    option: { series?: unknown; dataZoom?: unknown; legend?: { show?: boolean; bottom?: number } }
    onChartReady?: (chart: unknown) => void
    onEvents?: { datazoom?: (event: unknown) => void }
  }) => {
    latestOption = option
    zoomLastChart = onEvents?.datazoom
    if (!latestChart) {
      latestChart = {
        setOption: vi.fn(),
        convertToPixel: vi.fn((finder: { yAxisIndex?: number }, value: number) =>
          finder.yAxisIndex == null ? value * 100 : value * 10,
        ),
        convertFromPixel: vi.fn((finder: { xAxisIndex?: number }, value: number) =>
          finder.xAxisIndex == null ? value : value / 100,
        ),
        containPixel: vi.fn(() => pointerInGrid),
        getZr: () => ({ on: (event: string, handler: ZrHandler) => { zrHandlers[event] = handler } }),
        getHeight: vi.fn(() => 240),
        getDom: vi.fn(() => document.createElement('div')),
        isDisposed: vi.fn(() => false),
      }
    }
    onChartReady?.(latestChart)
    return <div data-testid="echarts" data-option={JSON.stringify(option)} />
  },
}))

// jsdom's IntersectionObserver never reports "in view", so render the settled value.
vi.mock('@/components/motion', () => ({
  AnimatedNumber: ({ value, format }: { value: number; format: (n: number) => string }) => (
    <span>{format(value)}</span>
  ),
}))

/** Moves the pointer over the canvas; x = 100 px maps to data index 1 in the mock. */
async function pointerAt(offsetX: number) {
  const move = zrHandlers.mousemove
  if (!move) throw new Error('chart did not register a zrender mousemove handler')
  await act(async () => {
    move({ offsetX, offsetY: 80 })
  })
}

async function pointerLeave() {
  const leave = zrHandlers.globalout
  if (!leave) throw new Error('chart did not register a zrender globalout handler')
  await act(async () => {
    leave({ offsetX: 0, offsetY: 0 })
  })
}

import {
  CORNER_PX,
  EnergyTimeSeriesChart,
  FILL_FLOOR,
  FEW_POINTS,
  FEW_POINTS_SMOOTHING,
  MANY_POINTS,
  MIN_CORNER_PX,
  stepSmoothing,
  cornerSizePx,
  SMALL_JUMP,
  SMALL_JUMP_SHARE,
  TALL_JUMP,
  TALL_JUMP_SHARE,
  fadeFill,
  inferSamplesPerDay,
  toSmoothStepPoints,
  transitionShare,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'

// Expectations follow the tuning constants so they can be adjusted by hand without editing tests.
describe('toSmoothStepPoints', () => {
  /** Last x at which the path still sits exactly on `level`, before it starts to move. */
  const flatUntil = (pts: Array<[number, number | null]>, level: number) =>
    Math.max(...pts.filter(([, y]) => y === level).map(([x]) => x))
  /** A 0 → 100 jump on a 100-unit axis is tall; its wall starts this far into the gap before x = 2. */
  const tallWallStart = 2 - TALL_JUMP_SHARE
  /** Corner size at a step width; corners below the visible minimum are left square and take no room. */
  const cornerAt = (pxPerStep: number) => {
    const size = cornerSizePx(pxPerStep)
    return size >= MIN_CORNER_PX ? size : 0
  }
  const corner = cornerAt(100)
  /** 10 px per step, 4 px jump: the wall is short, so the corner is capped at half its length. */
  const shortWallCap = Math.min(cornerSizePx(10), Math.hypot(SMALL_JUMP_SHARE * 10, 4) / 2)

  it('holds each value flat, then walls across the last slice of the gap for tall jumps', () => {
    // 100 px per step, 1 px per kW.
    const pts = toSmoothStepPoints([0, 0, 100, 100], { x: 100, y: 1 }, 100)
    // Flat until the corner begins before the wall, then lands on the 100 plateau.
    expect(flatUntil(pts.filter(([x]) => x < 2), 0)).toBeCloseTo(tallWallStart - corner / 100)
    expect(pts.every(([, y]) => y != null && y >= 0 && y <= 100)).toBe(true)
    const xs = pts.map(([x]) => x)
    expect(xs.every((x, i) => i === 0 || x >= xs[i - 1] - 1e-12)).toBe(true)
  })

  it.runIf(corner > 0)('rounds both corners instead of passing through the square vertices', () => {
    const pts = toSmoothStepPoints([0, 0, 100, 100], { x: 100, y: 1 }, 100)
    const onVertex = (x: number, y: number) => pts.some(([px, py]) => Math.abs(px - x) < 1e-9 && py === y)
    expect(onVertex(tallWallStart, 0)).toBe(false)
    expect(onVertex(2, 100)).toBe(false)
    // Corner points sit strictly between the plateau and the wall.
    const cornerStart = tallWallStart - corner / 100
    expect(pts.some(([x, y]) => x > cornerStart && x < tallWallStart && y != null && y > 0 && y < corner)).toBe(true)
  })

  it('grows the corner with the step width but never below CORNER_PX', () => {
    expect(cornerSizePx(1)).toBe(CORNER_PX)
    expect(cornerSizePx(1000)).toBeGreaterThan(CORNER_PX)
    const wide = toSmoothStepPoints([0, 0, 100, 100], { x: 100, y: 1 }, 100)
    const narrow = toSmoothStepPoints([0, 0, 100, 100], { x: 20, y: 1 }, 100)
    expect(flatUntil(wide.filter(([x]) => x < 2), 0)).toBeCloseTo(tallWallStart - cornerAt(100) / 100)
    expect(flatUntil(narrow.filter(([x]) => x < 2), 0)).toBeCloseTo(tallWallStart - cornerAt(20) / 20)
  })

  it.runIf(shortWallCap < cornerSizePx(10) && shortWallCap >= MIN_CORNER_PX)(
    'shrinks corners on short walls so they never overshoot the step',
    () => {
      const pts = toSmoothStepPoints([10, 10, 14, 14], { x: 10, y: 1 }, 100)
      expect(flatUntil(pts.filter(([x]) => x < 2), 10)).toBeCloseTo(2 - SMALL_JUMP_SHARE - shortWallCap / 10, 6)
      expect(pts.every(([, y]) => y != null && y >= 10 && y <= 14)).toBe(true)
    },
  )

  it('interpolates the wall width between small and tall jumps', () => {
    // On a 100-unit axis: at/below the small threshold, midway between thresholds, beyond the tall one (sign ignored).
    expect(transitionShare(SMALL_JUMP * 100 * 0.5, 100)).toBeCloseTo(SMALL_JUMP_SHARE)
    expect(transitionShare(((SMALL_JUMP + TALL_JUMP) / 2) * 100, 100)).toBeCloseTo((SMALL_JUMP_SHARE + TALL_JUMP_SHARE) / 2)
    expect(transitionShare(-Math.min(100, TALL_JUMP * 100 * 1.5), 100)).toBeCloseTo(TALL_JUMP_SHARE)
  })

  it('rounds few-point charts less: full rounding from MANY_POINTS, the least at FEW_POINTS or fewer', () => {
    expect(stepSmoothing(MANY_POINTS)).toBe(1)
    expect(stepSmoothing(96)).toBe(1)
    expect(stepSmoothing(FEW_POINTS)).toBeCloseTo(FEW_POINTS_SMOOTHING)
    expect(stepSmoothing(8)).toBeCloseTo(FEW_POINTS_SMOOTHING)
    const mid = stepSmoothing((FEW_POINTS + MANY_POINTS) / 2)
    expect(mid).toBeGreaterThan(FEW_POINTS_SMOOTHING)
    expect(mid).toBeLessThan(1)
    // At 24 points the wall starts later (narrower slant) and the corner is smaller than at full rounding.
    const sharp = toSmoothStepPoints([0, 0, 100, 100], { x: 100, y: 1 }, 100, stepSmoothing(FEW_POINTS))
    const sharpCorner = Math.min(cornerSizePx(100, FEW_POINTS_SMOOTHING), 50)
    expect(flatUntil(sharp.filter(([x]) => x < 2), 0)).toBeCloseTo(2 - TALL_JUMP_SHARE * FEW_POINTS_SMOOTHING - sharpCorner / 100)
    expect(flatUntil(sharp.filter(([x]) => x < 2), 0)).toBeGreaterThan(tallWallStart - corner / 100)
  })

  it('stays square without a pixel scale and breaks the line at gaps', () => {
    expect(toSmoothStepPoints([10, 20], null, 100)).toEqual([[0, 10], [1, 10], [1, 20]])
    expect(toSmoothStepPoints([5, null, 7], { x: 100, y: 1 }, 10)).toContainEqual([1, null])
  })

  it('handles a zoomed full-year series whose single run holds hundreds of thousands of points', () => {
    // Every hour changes level and every corner is rounded, so one gap-free run yields ~300k points.
    const values = Array.from({ length: 8760 * 2 }, (_, i) => (i % 2 === 0 ? 0 : 100))
    const pts = toSmoothStepPoints(values, { x: 40, y: 1 }, 100)
    expect(pts.length).toBeGreaterThan(150_000)
    expect(pts.at(-1)).toEqual([values.length - 1, 100])
  })
})

describe('fadeFill', () => {
  const alphas = (values: number[], axisPeak: number) =>
    fadeFill('#ff0000', values, 0.2, axisPeak).colorStops.map(({ offset, color }) => [
      +offset.toFixed(3),
      Number(color.match(/, ([\d.]+)\)$/)?.[1]),
    ])
  const full = 0.2
  const floor = +(0.2 * FILL_FLOOR).toFixed(4)

  it('fades toward the baseline but keeps a floor, on both sides of zero', () => {
    // Line reaching the axis peak: full strength at 100, floor at 0.
    expect(alphas([0, 50, 100], 100)).toEqual([[0, full], [1, floor], [1, floor]])
    // Negative only: floor at 0 (top), full at the -100 trough (bottom).
    expect(alphas([-100, -10], 100)).toEqual([[0, floor], [0, floor], [1, full]])
    // Crossing zero: 0 sits 3/4 down the 300 … -100 area.
    const crossing = alphas([300, -100], 300)
    expect(crossing[0]).toEqual([0, full])
    expect(crossing[1]).toEqual([0.75, floor])
  })

  it('gives lines on one axis the same opacity at the same height', () => {
    // A small line peaking at 25 on an axis whose tallest line reaches 100 is lighter at its top than the tall one,
    // and exactly as strong as the tall line is at 25.
    const small = alphas([0, 25], 100)[0][1]
    const tallAt25 = +(0.2 * (FILL_FLOOR + (1 - FILL_FLOOR) * 0.25)).toFixed(4)
    expect(small).toBe(tallAt25)
    expect(small).toBeLessThan(full)
  })
})

const SERIES: EnergyTimeSeriesSeries[] = [
  {
    id: 'solar',
    label: 'Solar',
    unit: 'kW',
    axis: 'power',
    values: [10, 42],
    color: 'var(--node-pv)',
    step: 'end',
  },
  {
    id: 'soe',
    label: 'SoE',
    unit: '%',
    axis: 'state',
    values: [44, 46],
    color: 'var(--node-bess)',
  },
]

function renderChart(series = SERIES, labels = ['00:00', '01:00']) {
  return render(
    <EnergyTimeSeriesChart
      labels={labels}
      series={series}
      title="Energy dispatch"
    />,
  )
}

describe('EnergyTimeSeriesChart', () => {
  beforeEach(() => {
    zrHandlers = {}
    pointerInGrid = true
    latestOption = null
    latestChart = null
    vi.stubGlobal('getComputedStyle', () => ({
      getPropertyValue: () => '',
    }))
  })

  it('shows dash until hover and updates filter values at the hovered step', async () => {
    renderChart()

    const solarFilter = screen.getByRole('button', { name: 'Toggle Solar visibility' })
    expect(solarFilter).toHaveTextContent('—')

    await pointerAt(100)
    expect(solarFilter).toHaveTextContent('42.0 kW')

    await pointerLeave()
    expect(solarFilter).toHaveTextContent('—')
  })

  it('clears the hover when the pointer leaves the plot grid', async () => {
    renderChart()
    const solarFilter = screen.getByRole('button', { name: 'Toggle Solar visibility' })

    await pointerAt(100)
    expect(solarFilter).toHaveTextContent('42.0 kW')

    pointerInGrid = false
    await pointerAt(100)
    expect(solarFilter).toHaveTextContent('—')
  })

  it('does not rebuild the ECharts option for hover-only state updates', async () => {
    renderChart()
    const initialOption = latestOption

    await pointerAt(100)

    expect(latestOption).toBe(initialOption)
  })

  it('keeps horizontal grid lines when only a % series is left visible', () => {
    renderChart()
    const readAxes = () => JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}').yAxis

    expect(readAxes()[0].splitLine.show).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Toggle Solar visibility' }))

    const [power, state] = readAxes()
    expect(state.splitLine.show).toBe(true)
    expect(power.splitLine.show).toBe(false)
    // The empty kW axis drops its numbers and unit instead of showing a meaningless scale.
    expect(power.axisLabel.show).toBe(false)
    expect(power.name).toBe('')
  })

  it('filters the selected series data without affecting other series', () => {
    renderChart()

    const solarFilter = screen.getByRole('button', { name: 'Toggle Solar visibility' })
    fireEvent.click(solarFilter)

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    expect(solarFilter).toHaveAttribute('aria-pressed', 'false')
    expect(option.series[0].id).toBe('solar')
    expect(option.series[0].data.every((p: [number, number | null]) => p[1] === null)).toBe(true)
    expect(option.series[1].id).toBe('soe')
    expect(option.series[1].data.some((p: [number, number | null]) => p[1] === 44)).toBe(true)
    expect(option.series[0]).not.toHaveProperty('markLine')
  })
  
  it('draws a custom solid hover rule and active points', async () => {
    renderChart()

    await pointerAt(100)

    expect(latestChart?.setOption).toHaveBeenCalledWith(
      expect.objectContaining({
        graphic: expect.arrayContaining([
          expect.objectContaining({
            id: 'energy-hover-line',
            type: 'line',
            style: expect.objectContaining({ lineWidth: 1, lineDash: [] }),
          }),
          expect.objectContaining({
            id: 'energy-hover-point-solar',
            type: 'circle',
            shape: expect.objectContaining({ r: 2.5 }),
            // Hollow: centre filled with the surface colour (white when the token is unresolved).
            style: expect.objectContaining({ fill: '#ffffff', lineWidth: 1.25 }),
          }),
        ]),
      }),
      expect.objectContaining({ replaceMerge: ['graphic'] }),
    )
  })

  it('renders varied 96-point stepped curves without spline smoothing', () => {
    const values = Array.from({ length: 96 }, (_, index) => index % 24)
    renderChart([{ ...SERIES[0], values }], values.map((_, index) => `00:${String(index).padStart(2, '0')}`))

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    expect(option.xAxis.max).toBe(95)
    expect(option.series[0].data.length).toBeGreaterThan(96)
    expect(option.series[0].data.at(-1)[1]).toBe(23)
    // A single day needs no zoom slider.
    expect(option.dataZoom).toBeUndefined()
  })

  describe('day / year window', () => {
    // Two days of hourly data; each sample's value is its absolute index.
    const twoDays = Array.from({ length: 48 }, (_, index) => index)
    const hourLabels = twoDays.map((index) => `Jan ${String(Math.floor(index / 24) + 1).padStart(2, '0')} ${String(index % 24).padStart(2, '0')}:00`)
    const renderTwoDays = () =>
      render(
        <EnergyTimeSeriesChart labels={hourLabels} series={[{ ...SERIES[0], values: twoDays }]} samplesPerDay={24} />,
      )
    const readOption = () => JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    const ys = () => readOption().series[0].data.map((point: [number, number | null]) => point[1])

    it('shows one day at a time and steps to the next day', () => {
      renderTwoDays()
      expect(readOption().xAxis.max).toBe(23)
      expect(Math.max(...ys())).toBe(23)
      expect(screen.getByText('Jan 01')).toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: 'Next day' }))
      expect(Math.min(...ys())).toBe(24)
      expect(Math.max(...ys())).toBe(47)
      expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled()
    })

    it('switches to the whole range with a zoom slider, and a click there opens that day', async () => {
      renderTwoDays()
      fireEvent.click(screen.getByRole('radio', { name: 'All days' }))
      expect(readOption().xAxis.max).toBe(47)
      expect(readOption().dataZoom).toHaveLength(2)

      // The mock maps x = 100 px to index 1, so 3000 px is sample 30: the second day.
      await act(async () => {
        zrHandlers.click?.({ offsetX: 3000, offsetY: 80 })
      })
      expect(readOption().xAxis.max).toBe(23)
      expect(Math.min(...ys())).toBe(24)
    })

    it('links date, cursor and zoom without changing charts outside the result', async () => {
      const solar = [{ ...SERIES[0], values: twoDays }]
      const chart = (title: string, values = solar) => (
        <EnergyTimeSeriesChart title={title} labels={hourLabels} series={values} samplesPerDay={24} />
      )
      render(
        <>
          {chart('Another result')}
          <EnergyTimeSeriesLink>
            {chart('Substation')}
            {chart('Building', [{ ...solar[0], values: twoDays.map((value) => value * 2) }])}
          </EnergyTimeSeriesLink>
        </>,
      )
      const first = within(screen.getByRole('region', { name: 'Substation' }))
      const second = within(screen.getByRole('region', { name: 'Building' }))
      const other = within(screen.getByRole('region', { name: 'Another result' }))
      const seriesToggle = (scope: typeof first) => scope.getByRole('button', { name: 'Toggle Solar visibility' })
      const option = (scope: typeof first) => JSON.parse(scope.getByTestId('echarts').getAttribute('data-option') ?? '{}')

      fireEvent.click(first.getByRole('button', { name: 'Next day' }))
      expect(second.getByText('Jan 02')).toBeVisible()
      expect(other.getByText('Jan 01')).toBeVisible()
      await pointerAt(100)
      expect(seriesToggle(first)).toHaveTextContent('25.0 kW')
      expect(seriesToggle(second)).toHaveTextContent('50.0 kW')
      expect(seriesToggle(other)).toHaveTextContent('—')
      await pointerLeave()
      expect(seriesToggle(first)).toHaveTextContent('—')
      expect(seriesToggle(second)).toHaveTextContent('—')

      fireEvent.click(first.getByRole('radio', { name: 'All days' }))
      expect(second.getByRole('radio', { name: 'All days' })).toHaveAttribute('aria-checked', 'true')
      await act(async () => zoomLastChart?.({ start: 20, end: 65 }))
      expect(option(first).dataZoom[0]).toMatchObject({ start: 20, end: 65 })
      expect(option(second).dataZoom[0]).toMatchObject({ start: 20, end: 65 })
      expect(option(other).dataZoom).toBeUndefined()
    })
  })

  it('infers samples per day from the step between label times', () => {
    expect(inferSamplesPerDay(['00:00', '00:15'])).toBe(96)
    expect(inferSamplesPerDay(['Jan 01 23:00', 'Jan 02 00:00'])).toBe(24)
    expect(inferSamplesPerDay(['t1', 't2'])).toBeUndefined()
  })


  it.each([24, 168, 8760, 35040])('accepts %d-point EMS series', (pointCount) => {
    const values = Array.from({ length: pointCount }, (_, index) => index % 100)
    const labels = values.map((_, index) => `t${index}`)

    renderChart([{ ...SERIES[0], values }], labels)

    expect(screen.getByTestId('echarts')).toBeInTheDocument()
  })

  it('renders a quiet empty state when no finite values exist', () => {
    renderChart([{ ...SERIES[0], values: [Number.NaN, Number.POSITIVE_INFINITY] }], ['00:00', '01:00'])

    expect(screen.getByText('No data')).toBeVisible()
    expect(screen.queryByTestId('echarts')).toBeNull()
  })
})
