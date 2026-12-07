import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type {
  DefaultLabelFormatterCallbackParams,
  EChartsOption,
  TooltipComponentFormatterCallbackParams,
} from 'echarts'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AppError from '@/app/error'
import GlobalError from '@/app/global-error'
import { HomeComposer } from '@/components/dashboard/home-composer'
import { RouteError } from '@/components/layout/route-error'
import { DispatchHeatmap, type HeatmapDataPoint } from '@/components/optimization/dispatch-heatmap'
import { ParetoFrontierPlot, type ParetoPoint } from '@/components/optimization/pareto-frontier-plot'
import { ShapChart } from '@/components/optimization/shap-chart'
import type { Experiment } from '@/lib/api'

const capturedOptions: EChartsOption[] = []

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: ({ option }: { option: EChartsOption }) => {
    capturedOptions.push(option)
    return <div data-testid="mock-echarts" />
  },
}))

const mockAgent = vi.hoisted(() => ({
  draft: '',
  setDraft: vi.fn(),
  open: vi.fn(),
  openFullView: vi.fn(),
  isOpen: false,
  fullView: false,
  send: vi.fn(),
  pending: false,
  enqueue: vi.fn(),
  newConversation: vi.fn(),
}))

vi.mock('@/components/agent/agent-provider', () => ({
  useAgent: () => mockAgent,
}))

const sampleRun: Experiment = {
  id: 77,
  name: 'Campus peak shaving',
  environmentId: 3,
  environmentName: 'TU/e Campus',
  engineId: 'metalearn',
  engineName: 'metalearn',
  service: 'optimisation',
  datasetId: 1,
  targetColumn: null,
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['milp'],
  kpiIds: [],
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2026-05-12T10:00:00Z',
  completedAt: '2026-05-12T10:01:00Z',
  durationSec: 60,
  forecastHorizonDays: 1,
}

function getLatestOption(): EChartsOption {
  const latest = capturedOptions[capturedOptions.length - 1]
  expect(latest).toBeDefined()
  return latest
}

function getTooltipFormatter(
  option: EChartsOption,
): (params: TooltipComponentFormatterCallbackParams) => string {
  const tooltip = Array.isArray(option.tooltip) ? option.tooltip[0] : option.tooltip
  expect(tooltip).toBeDefined()
  expect(typeof tooltip?.formatter).toBe('function')
  return tooltip?.formatter as (params: TooltipComponentFormatterCallbackParams) => string
}

function makeCallbackParam(
  overrides: Partial<DefaultLabelFormatterCallbackParams>,
): DefaultLabelFormatterCallbackParams {
  return {
    componentType: 'series',
    componentSubType: 'bar',
    componentIndex: 0,
    name: '',
    dataIndex: 0,
    data: null,
    value: 0,
    $vars: [],
    ...overrides,
  }
}

describe('Error boundaries DS compliance', () => {
  it('renders AppError with DS Button for Retry and dashboard link', () => {
    const reset = vi.fn()
    render(<AppError error={new Error('Boot failure')} reset={reset} />)

    expect(screen.getByRole('alert')).toHaveTextContent('Application failed to load')
    expect(screen.getByText('Boot failure')).toBeInTheDocument()

    const retryButton = screen.getByRole('button', { name: 'Retry' })
    expect(retryButton).toHaveAttribute('data-slot', 'button')
    fireEvent.click(retryButton)
    expect(reset).toHaveBeenCalledTimes(1)

    const backLink = screen.getByRole('link', { name: 'Back to dashboard' })
    expect(backLink).toHaveAttribute('href', '/dashboard')
    expect(backLink).toHaveAttribute('data-slot', 'button')
  })

  it('renders AppError fallback message when error.message is empty', () => {
    render(<AppError error={new Error('')} reset={vi.fn()} />)
    expect(screen.getByText('An unexpected error occurred.')).toBeInTheDocument()
  })

  it('renders GlobalError with DS Button for Try again and Link for Go home', () => {
    const reset = vi.fn()
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      render(<GlobalError error={new Error('Root crash')} reset={reset} />)
    } finally {
      errorSpy.mockRestore()
    }

    expect(screen.getByRole('heading', { name: 'Something went wrong' })).toBeInTheDocument()
    expect(screen.getByText('Root crash')).toBeInTheDocument()

    const tryAgainButton = screen.getByRole('button', { name: 'Try again' })
    expect(tryAgainButton).toHaveAttribute('data-slot', 'button')
    fireEvent.click(tryAgainButton)
    expect(reset).toHaveBeenCalledTimes(1)

    const homeLink = screen.getByRole('link', { name: 'Go home' })
    expect(homeLink).toHaveAttribute('href', '/')
    expect(homeLink).toHaveAttribute('data-slot', 'button')
  })

  it('renders RouteError with DS controls and fallback messaging', () => {
    const reset = vi.fn()
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const { rerender } = render(
        <RouteError error={new Error('Schedule failed')} reset={reset} label="Schedules" />,
      )

      expect(screen.getByRole('alert')).toHaveTextContent('Schedules failed to load')
      expect(screen.getByText('Schedule failed')).toBeInTheDocument()

      const retryButton = screen.getByRole('button', { name: 'Retry' })
      expect(retryButton).toHaveAttribute('data-slot', 'button')
      fireEvent.click(retryButton)
      expect(reset).toHaveBeenCalledTimes(1)

      const backLink = screen.getByRole('link', { name: 'Back to dashboard' })
      expect(backLink).toHaveAttribute('href', '/dashboard')

      rerender(<RouteError error={undefined} reset={reset} />)
      expect(screen.getByRole('alert')).toHaveTextContent('This section failed to load')
      expect(screen.getByText('An unexpected error occurred.')).toBeInTheDocument()
    } finally {
      errorSpy.mockRestore()
    }
  })
})

describe('HomeComposer DS controls and interactions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockAgent.draft = ''
    mockAgent.isOpen = false
    mockAgent.fullView = false
    mockAgent.pending = false
    mockAgent.send.mockResolvedValue(true)
    mockAgent.newConversation.mockResolvedValue(undefined)
  })

  it('disables submit when empty, updates draft on typing, and distinguishes Enter vs Shift+Enter', async () => {
    const onActiveChange = vi.fn()
    const { rerender } = render(
      <HomeComposer
        run={sampleRun}
        siteName="TU/e Campus"
        context="TU/e Campus · EXP-77"
        active={false}
        onActiveChange={onActiveChange}
      />,
    )

    const textbox = screen.getByRole('textbox', { name: 'Ask the AI agent' })
    expect(textbox).toHaveAttribute('data-slot', 'textarea')
    expect(screen.getByRole('button', { name: 'Send to the AI agent' })).toBeDisabled()

    fireEvent.change(textbox, { target: { value: 'Summarize peak demand' } })
    expect(mockAgent.setDraft).toHaveBeenCalledWith('Summarize peak demand')

    mockAgent.draft = 'Summarize peak demand'
    rerender(
      <HomeComposer
        run={sampleRun}
        siteName="TU/e Campus"
        context="TU/e Campus · EXP-77"
        active={true}
        onActiveChange={onActiveChange}
      />,
    )

    const sendButton = screen.getByRole('button', { name: 'Send to the AI agent' })
    expect(sendButton).toBeEnabled()

    // Shift+Enter inserts newline instead of submitting
    fireEvent.keyDown(textbox, { key: 'Enter', shiftKey: true, keyCode: 13 })
    expect(mockAgent.send).not.toHaveBeenCalled()

    // Plain Enter submits
    fireEvent.keyDown(textbox, { key: 'Enter', keyCode: 13 })
    await waitFor(() => expect(mockAgent.send).toHaveBeenCalledWith('Summarize peak demand'))
    expect(mockAgent.newConversation).toHaveBeenCalledTimes(1)
    expect(mockAgent.openFullView).toHaveBeenCalledTimes(1)
    expect(mockAgent.setDraft).toHaveBeenCalledWith('')
  })

  it('renders DS Button for removing attached files and submits attachment metadata', async () => {
    render(
      <HomeComposer
        run={sampleRun}
        context="TU/e Campus · EXP-77"
        active={false}
        onActiveChange={vi.fn()}
      />,
    )

    const fileInput = screen.getByLabelText('Upload attachment')
    const csvFile = new File(['hour,kw\n0,12.5'], 'tariff.csv', { type: 'text/csv' })
    fireEvent.change(fileInput, { target: { files: [csvFile] } })

    const removeBtn = await screen.findByRole('button', { name: 'Remove attachment tariff.csv' })
    expect(removeBtn).toHaveAttribute('data-slot', 'button')
    expect(screen.getByRole('button', { name: 'Send to the AI agent' })).toBeEnabled()

    fireEvent.click(removeBtn)
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Remove attachment tariff.csv' })).not.toBeInTheDocument(),
    )
    expect(screen.getByRole('button', { name: 'Send to the AI agent' })).toBeDisabled()

    // Re-attach and submit
    fireEvent.change(fileInput, { target: { files: [csvFile] } })
    await screen.findByRole('button', { name: 'Remove attachment tariff.csv' })
    fireEvent.click(screen.getByRole('button', { name: 'Send to the AI agent' }))
    await waitFor(() =>
      expect(mockAgent.send).toHaveBeenCalledWith('[Attached files: tariff.csv]'),
    )
  })
})

describe('Optimization charts strict typing & non-finite hardening', () => {
  beforeEach(() => {
    capturedOptions.length = 0
  })

  describe('ShapChart', () => {
    it('formats tooltips and bar labels with strict types for normal values', () => {
      render(
        <ShapChart
          featureImportance={{
            battery_capacity_kwh: 0.25,
            price_signal: -0.1,
          }}
          topFeatures={['battery_capacity_kwh', 'price_signal']}
          algorithm="SAC"
          computationTime={1.75}
        />,
      )

      const option = getLatestOption()
      const formatTooltip = getTooltipFormatter(option)
      const positiveHtml = formatTooltip([
        makeCallbackParam({ name: 'battery_capacity_kwh', value: 0.25 }),
      ])
      expect(positiveHtml).toContain('battery_capacity_kwh')
      expect(positiveHtml).toContain('0.2500')
      expect(positiveHtml).toContain('Positive impact on cost')

      const negativeHtml = formatTooltip(
        makeCallbackParam({ name: 'price_signal', value: -0.1 }),
      )
      expect(negativeHtml).toContain('0.1000')
      expect(negativeHtml).toContain('Negative impact on cost')

      const series = Array.isArray(option.series) ? option.series[0] : option.series
      expect(series?.type).toBe('bar')
      const labelFormatter =
        series && series.type === 'bar' ? series.label?.formatter : undefined
      expect(typeof labelFormatter).toBe('function')
      if (typeof labelFormatter === 'function') {
        expect(labelFormatter(makeCallbackParam({ value: -0.125 }))).toBe('0.125')
        expect(labelFormatter(makeCallbackParam({ value: Number.NaN }))).toBe('0.000')
      }
    })

    it('handles empty and non-finite inputs safely', () => {
      const { rerender } = render(
        <ShapChart featureImportance={{}} topFeatures={[]} algorithm="MILP" />,
      )
      expect(screen.getByText(/Showing 0 of 0 features/)).toBeInTheDocument()

      rerender(
        <ShapChart
          featureImportance={{
            broken_nan: Number.NaN,
            broken_inf: Number.POSITIVE_INFINITY,
            valid_feat: -0.4,
          }}
          topFeatures={['broken_nan', 'broken_inf', 'valid_feat']}
          algorithm="MILP"
          computationTime={Number.POSITIVE_INFINITY}
        />,
      )

      const option = getLatestOption()
      const series = Array.isArray(option.series) ? option.series[0] : option.series
      const barData = (series?.data ?? []) as Array<{ value: number }>
      expect(barData.every((entry) => Number.isFinite(entry.value))).toBe(true)
      expect(barData[0]?.value).toBe(-0.4)

      const formatTooltip = getTooltipFormatter(option)
      expect(formatTooltip([])).toBe('')
      const nanTooltip = formatTooltip([
        makeCallbackParam({ name: 'broken_nan', value: Number.NaN }),
      ])
      expect(nanTooltip).toContain('0.0000')
      expect(nanTooltip).not.toContain('NaN')
    })
  })

  describe('DispatchHeatmap', () => {
    it('renders normal heatmap data and formats tooltip cleanly', () => {
      const data: HeatmapDataPoint[] = [
        { hour: 0, asset: 'Battery', value: 4.5 },
        { hour: 1, asset: 'Grid', value: -3.25 },
      ]
      render(<DispatchHeatmap data={data} />)

      const option = getLatestOption()
      const formatTooltip = getTooltipFormatter(option)
      const exportHtml = formatTooltip(makeCallbackParam({ data: [0, 0, 4.5] }))
      expect(exportHtml).toContain('Battery')
      expect(exportHtml).toContain('Export')
      expect(exportHtml).toContain('4.50 kW')

      const importHtml = formatTooltip(makeCallbackParam({ data: [1, 1, -3.25] }))
      expect(importHtml).toContain('Grid')
      expect(importHtml).toContain('Import')
      expect(importHtml).toContain('3.25 kW')
    })

    it('renders empty state for empty or all-non-finite inputs and guards visualMap bounds', () => {
      const { rerender } = render(<DispatchHeatmap data={[]} />)
      expect(screen.getByText('No dispatch data')).toBeInTheDocument()

      rerender(
        <DispatchHeatmap
          data={[
            { hour: 0, asset: 'Battery', value: Number.NaN },
            { hour: Number.POSITIVE_INFINITY, asset: 'Battery', value: 2.0 },
          ]}
        />,
      )
      expect(screen.getByText('No dispatch data')).toBeInTheDocument()

      rerender(
        <DispatchHeatmap
          data={[
            { hour: 0, asset: 'Battery', value: Number.POSITIVE_INFINITY },
            { hour: 1, asset: 'Battery', value: 6.5 },
          ]}
        />,
      )

      const option = getLatestOption()
      const visualMap = Array.isArray(option.visualMap) ? option.visualMap[0] : option.visualMap
      expect(visualMap?.min).toBe(-6.5)
      expect(visualMap?.max).toBe(6.5)

      const formatTooltip = getTooltipFormatter(option)
      expect(formatTooltip(makeCallbackParam({ data: [0, 0, Number.NaN] }))).toBe('')
      expect(formatTooltip(makeCallbackParam({ data: null }))).toBe('')
    })
  })

  describe('ParetoFrontierPlot', () => {
    it('renders optimal and dominated points and formats tooltips with strict types', () => {
      const points: ParetoPoint[] = [
        { algorithm: 'MILP', cost_eur: 100.5, runtime_s: 4.2, emissions_kg: 300, is_dominated: false },
        { algorithm: 'Heuristic', cost_eur: 112.0, runtime_s: 0.4, emissions_kg: 320, is_dominated: false },
        { algorithm: 'MPC', cost_eur: 130.0, runtime_s: 3.1, emissions_kg: 350, is_dominated: true },
      ]
      render(<ParetoFrontierPlot points={points} xMetric="runtime_s" yMetric="cost_eur" />)

      const option = getLatestOption()
      const formatTooltip = getTooltipFormatter(option)

      const optimalHtml = formatTooltip(
        makeCallbackParam({
          data: { value: [4.2, 100.5], algorithm: 'MILP', status: 'optimal' },
          value: [4.2, 100.5],
        }),
      )
      expect(optimalHtml).toContain('MILP')
      expect(optimalHtml).toContain('Pareto optimal')
      expect(optimalHtml).toContain('4.20')
      expect(optimalHtml).toContain('100.50')

      const dominatedHtml = formatTooltip(
        makeCallbackParam({
          data: { value: [3.1, 130.0], algorithm: 'MPC', status: 'dominated' },
          value: [3.1, 130.0],
        }),
      )
      expect(dominatedHtml).toContain('MPC')
      expect(dominatedHtml).toContain('Dominated')
    })

    it('handles empty and non-finite point coordinates safely', () => {
      const { rerender } = render(<ParetoFrontierPlot points={[]} />)
      expect(screen.getByText('No completed runs')).toBeInTheDocument()

      rerender(
        <ParetoFrontierPlot
          points={[
            { algorithm: 'BadNaN', cost_eur: Number.NaN, runtime_s: 1.0, is_dominated: false },
            { algorithm: 'BadInf', cost_eur: 90, runtime_s: Number.POSITIVE_INFINITY, is_dominated: true },
          ]}
        />,
      )
      expect(screen.getByText('No completed runs')).toBeInTheDocument()

      rerender(
        <ParetoFrontierPlot
          points={[
            { algorithm: 'BadNaN', cost_eur: Number.NaN, runtime_s: 1.0, is_dominated: false },
            { algorithm: 'ValidAlgo', cost_eur: 95, runtime_s: 1.5, is_dominated: false },
          ]}
        />,
      )
      expect(
        screen.getByRole('img', {
          name: 'Pareto frontier plot: 1 optimal solutions and 0 dominated solutions',
        }),
      ).toBeInTheDocument()

      const option = getLatestOption()
      const formatTooltip = getTooltipFormatter(option)
      expect(
        formatTooltip(
          makeCallbackParam({
            data: { value: [Number.NaN, 95], algorithm: 'BadNaN', status: 'optimal' },
            value: [Number.NaN, 95],
          }),
        ),
      ).toBe('')
    })
  })
})
