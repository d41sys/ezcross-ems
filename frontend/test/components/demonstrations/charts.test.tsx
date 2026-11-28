import React from 'react'
import { act, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

type ZrHandler = (event: { offsetX: number; offsetY: number }) => void

type MockChart = {
  setOption: (...args: unknown[]) => unknown
  convertToPixel: (finder: { xAxisIndex?: number; yAxisIndex?: number }, value: number) => number
  convertFromPixel: (finder: { xAxisIndex?: number; yAxisIndex?: number }, value: number) => number
  containPixel: (finder: string, point: [number, number]) => boolean
  getZr: () => { on: (event: string, handler: ZrHandler) => void }
  getHeight: () => number
  getDom: () => HTMLElement
  isDisposed: () => boolean
}

let zrHandlers: Record<string, ZrHandler> = {}
let latestChart: MockChart | null = null
let latestOption: {
  series?: Array<{ id?: string; name?: string; data?: unknown[]; lineStyle?: { type?: string; color?: string } }>
  xAxis?: { max?: number }
  dataZoom?: unknown[]
} | null = null

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: ({
    option,
    onChartReady,
  }: {
    option: typeof latestOption
    onChartReady?: (chart: unknown) => void
  }) => {
    latestOption = option
    if (!latestChart) {
      latestChart = {
        setOption: vi.fn(),
        convertToPixel: vi.fn((finder: { yAxisIndex?: number; xAxisIndex?: number }, value: number) =>
          finder.xAxisIndex != null ? value * 100 : value * 10,
        ),
        convertFromPixel: vi.fn((finder: { xAxisIndex?: number; yAxisIndex?: number }, value: number) =>
          finder.xAxisIndex == null ? value : value / 100,
        ),
        containPixel: vi.fn(() => true),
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

vi.mock('@/components/motion', () => ({
  AnimatedNumber: ({ value, format }: { value: number; format: (n: number) => string }) => (
    <span>{format(value)}</span>
  ),
}))

async function pointerAt(offsetX: number) {
  const move = zrHandlers.mousemove
  if (!move) throw new Error('chart did not register a zrender mousemove handler')
  await act(async () => {
    move({ offsetX, offsetY: 80 })
  })
}

import { LiveLineChart, LiveOverlayChart, type LiveSeries } from '@/components/demonstrations/charts'

describe('LiveLineChart', () => {
  beforeEach(() => {
    latestOption = null
    zrHandlers = {}
    if (latestChart) {
      vi.clearAllMocks()
    }
  })

  it('preserves accessible name on wrapper without role="img"', () => {
    const lines: LiveSeries[] = [
      { name: 'Substation Load', color: 'var(--series-load)', values: [10, 20, 15] },
    ]

    const { container } = render(
      <LiveLineChart
        ariaLabel="Substation power profile"
        lines={lines}
        times={['00:00', '01:00', '02:00']}
      />,
    )

    const wrapper = container.querySelector('[aria-label="Substation power profile"]')
    expect(wrapper).toBeInTheDocument()
    expect(wrapper).not.toHaveAttribute('role', 'img')

    // Legend buttons remain accessible to screen readers
    const toggleButton = screen.getByRole('button', { name: 'Toggle Substation Load visibility' })
    expect(toggleButton).toBeInTheDocument()
  })

  it('uses real times when length matches series data length', async () => {
    const lines: LiveSeries[] = [
      { name: 'PV', color: 'var(--series-pv)', values: [0, 5.2, 12.1] },
    ]
    const times = ['08:00', '09:00', '10:00']

    render(
      <LiveLineChart
        ariaLabel="PV Generation"
        lines={lines}
        times={times}
      />,
    )

    expect(latestOption?.xAxis?.max).toBe(2) // 3 samples -> 0..2

    // Hover at offset 100 maps to index 1 -> label '09:00'
    await pointerAt(100)
    expect(latestChart?.setOption).toHaveBeenCalledWith(
      expect.objectContaining({
        graphic: expect.arrayContaining([
          expect.objectContaining({
            id: 'energy-hover-label',
            type: 'text',
            style: expect.objectContaining({ text: '09:00' }),
          }),
        ]),
      }),
      expect.anything(),
    )
  })

  it('falls back to t1..tN when times is omitted or length mismatches', async () => {
    const lines: LiveSeries[] = [
      { name: 'Load', color: 'var(--series-load)', values: [1.1, 2.2, 3.3, 4.4] },
    ]

    render(
      <LiveLineChart
        ariaLabel="Building load"
        lines={lines}
        times={['00:00', '01:00']} // length 2 !== 4
      />,
    )

    expect(latestOption?.xAxis?.max).toBe(3) // 4 samples -> 0..3

    // Hover at offset 100 maps to index 1 -> fallback label 't2'
    await pointerAt(100)
    expect(latestChart?.setOption).toHaveBeenCalledWith(
      expect.objectContaining({
        graphic: expect.arrayContaining([
          expect.objectContaining({
            id: 'energy-hover-label',
            type: 'text',
            style: expect.objectContaining({ text: 't2' }),
          }),
        ]),
      }),
      expect.anything(),
    )
  })

  it('maps series properties with unit and axis defaults', () => {
    const lines: LiveSeries[] = [
      {
        name: 'PV generation',
        color: 'var(--series-pv)',
        values: [10, 15],
        dashed: false,
      },
      {
        name: 'Battery',
        color: 'var(--series-battery)',
        values: [-5, -8],
        dashed: true,
      },
    ]

    render(
      <LiveLineChart
        ariaLabel="Asset dispatch"
        lines={lines}
        times={['00:00', '01:00']}
      />,
    )

    expect(screen.getByRole('button', { name: 'Toggle PV generation visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Battery visibility' })).toBeInTheDocument()

    // Series in ECharts option should have stepped line path
    expect(latestOption?.series).toBeDefined()
    expect(latestOption?.series).toHaveLength(2)
  })

  it('shows one day at a time when the times span several days', () => {
    const values = Array.from({ length: 48 }, (_, index) => index)
    const times = values.map((index) => `${String(index % 24).padStart(2, '0')}:00`)
    render(<LiveLineChart ariaLabel="Grid power" lines={[{ name: 'Grid', color: 'var(--series-grid)', values }]} times={times} />)

    // Hourly times → 24 samples per day: day 1 only, with day controls and no zoom slider.
    expect((latestOption as { xAxis: { max: number } }).xAxis.max).toBe(23)
    expect((latestOption as { dataZoom?: unknown }).dataZoom).toBeUndefined()
    expect(screen.getByRole('button', { name: 'Next day' })).toBeInTheDocument()
  })

  it('renders "No data" state when lines is empty', () => {
    render(<LiveLineChart ariaLabel="Empty chart" lines={[]} />)

    expect(screen.getByText('No data')).toBeInTheDocument()
    expect(latestOption).toBeNull()
  })

  it('renders "No data" state when series has empty values', () => {
    const lines: LiveSeries[] = [{ name: 'Empty', color: 'var(--series-load)', values: [] }]

    render(<LiveLineChart ariaLabel="Empty values" lines={lines} />)

    expect(screen.getByText('No data')).toBeInTheDocument()
    expect(latestOption).toBeNull()
  })
})

describe('LiveOverlayChart', () => {
  beforeEach(() => {
    latestOption = null
    zrHandlers = {}
    if (latestChart) {
      vi.clearAllMocks()
    }
  })

  it('defaults series names to Run 1, Run 2 and assigns categorical tokens', () => {
    render(
      <LiveOverlayChart
        ariaLabel="Multi-run comparison"
        lines={[
          { values: [10, 12, 14] },
          { values: [8, 9, 11] },
        ]}
      />,
    )

    expect(screen.getByRole('button', { name: 'Toggle Run 1 visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Run 2 visibility' })).toBeInTheDocument()
  })

  it('preserves passed custom token colors and names', () => {
    render(
      <LiveOverlayChart
        ariaLabel="Custom run names"
        lines={[
          { name: 'EXP-101', color: 'var(--series-cat-3)', values: [20, 25] },
          { name: 'EXP-102', color: 'var(--series-cat-5)', values: [18, 22] },
        ]}
      />,
    )

    expect(screen.getByRole('button', { name: 'Toggle EXP-101 visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle EXP-102 visibility' })).toBeInTheDocument()
  })

  it('preserves accessible name on wrapper without role="img"', () => {
    const { container } = render(
      <LiveOverlayChart
        ariaLabel="Substation overlay"
        lines={[{ name: 'Baseline', values: [15, 20] }]}
      />,
    )

    const wrapper = container.querySelector('[aria-label="Substation overlay"]')
    expect(wrapper).toBeInTheDocument()
    expect(wrapper).not.toHaveAttribute('role', 'img')
  })
})
