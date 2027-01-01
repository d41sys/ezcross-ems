import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  ForecastChart,
  OptimizationResultsChart,
  OptimizationDispatchChart,
  AggregatorSubstationChart,
  BuildingDispatchChart,
} from '@/components/experiments/results-chart'

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: ({ option }: { option: unknown }) => (
    <div data-testid="echarts" data-option={JSON.stringify(option)} />
  ),
}))

vi.mock('@/components/providers/theme-provider', () => ({
  useTheme: () => ({ resolvedTheme: 'dark' }),
}))

const data = [
  { t: '00:00', forecasted: 2.1, actual: 2.0 },
  { t: '00:15', forecasted: 2.5, actual: 2.4 },
  { t: '12:00', forecasted: 3.1, actual: 3.0 },
]

describe('ForecastChart', () => {
  it('plots actual and forecast on the shared energy time-series chart', () => {
    render(<ForecastChart data={data} allData={data} />)
    expect(screen.getByText('Forecast vs actual')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Actual visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Forecasted visibility' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Toggle P10 visibility' })).toBeNull()
  })

  it('adds the P10–P90 interval as one band only when rows carry the quantiles', () => {
    const { unmount } = render(<ForecastChart data={data} allData={data} />)
    expect(screen.queryByRole('button', { name: 'Toggle P10–P90 visibility' })).toBeNull()
    unmount()
    const banded = data.map((d) => ({ ...d, p10: d.forecasted - 0.3, p90: d.forecasted + 0.3 }))
    render(<ForecastChart data={banded} allData={banded} />)
    expect(screen.getByRole('button', { name: 'Toggle P10–P90 visibility' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Toggle P10 visibility' })).toBeNull()
  })

  it('switches to the per-step forecast error series', async () => {
    render(<ForecastChart data={data} allData={data} />)
    await userEvent.click(screen.getByRole('radio', { name: 'Error' }))
    expect(screen.getByRole('button', { name: 'Toggle Forecast − actual visibility' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Toggle Actual visibility' })).toBeNull()
  })

  it('shows the empty state without data', () => {
    render(<ForecastChart data={[]} allData={[]} />)
    expect(screen.getByText('No data for this selection')).toBeInTheDocument()
  })
})

describe('OptimizationResultsChart', () => {
  const perAlgorithm = {
    rule_based: {
      status: 'optimal',
      kpis: {
        total_cost_eur: 1200,
        peak_reduction_pct: 8.5,
      },
    },
    milp: {
      status: 'optimal',
      kpis: {
        total_cost_eur: 1560,
        peak_reduction_pct: 11.2,
      },
    },
    mpc: {
      status: 'error',
      kpis: {},
      error: 'MPC unavailable',
    },
  }

  it('renders a comparison chart for optimisation algorithms with built-in card header', () => {
    render(<OptimizationResultsChart perAlgorithm={perAlgorithm} kpiIds={['total_cost_eur', 'peak_reduction_pct']} />)

    expect(screen.getByText('Optimisation KPI comparison')).toBeTruthy()
    expect(screen.getByTestId('echarts')).toBeTruthy()
  })

  it('builds one bar series per selected KPI and includes all algorithm labels', () => {
    render(<OptimizationResultsChart perAlgorithm={perAlgorithm} kpiIds={['total_cost_eur', 'peak_reduction_pct']} />)

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    expect(option.xAxis.data).toEqual(['rule_based', 'milp', 'mpc'])
    expect(option.series.map((s: { name: string }) => s.name)).toEqual(['Energy cost', 'Peak reduction'])
    expect(option.series[0].data).toEqual([1200, 1560, null])
    expect(option.series[1].data).toEqual([8.5, 11.2, null])
    // Mixed unit families split onto left (magnitude) and right (%) axes with 10-slot categorical palette.
    expect(Array.isArray(option.yAxis)).toBe(true)
    expect(option.series[0].yAxisIndex).toBe(0)
    expect(option.series[1].yAxisIndex).toBe(1)
    expect(option.color).toHaveLength(10)
  })

  it('keeps a negative percent KPI inside the percent axis on a split-axis chart', () => {
    // The aggregator does not clamp peak reduction: a run that raises the peak reports a negative %.
    render(
      <OptimizationResultsChart
        perAlgorithm={{
          rule_based: { status: 'optimal', kpis: { total_cost_eur: 1200, peak_reduction_pct: 8.5 } },
          milp: { status: 'optimal', kpis: { total_cost_eur: -40, peak_reduction_pct: -12.5 } },
        }}
        kpiIds={['total_cost_eur', 'peak_reduction_pct']}
      />,
    )

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    const pctAxis = option.yAxis[option.series[1].yAxisIndex]
    for (const value of option.series[1].data) {
      expect(value).toBeGreaterThanOrEqual(pctAxis.min)
      expect(value).toBeLessThanOrEqual(pctAxis.max)
    }
  })

  it('renders a no-data state when no KPI values are available', () => {
    render(<OptimizationResultsChart perAlgorithm={{ mpc: { status: 'error', kpis: {}, error: 'Unavailable' } }} kpiIds={['total_cost_eur']} />)

    expect(screen.getByText('No numeric optimisation KPIs were returned for charting.')).toBeTruthy()
  })
})
describe('OptimizationDispatchChart', () => {
  const dispatchData = [
    // `soc` on engine rows is the runner's `soc_kwh`: stored energy.
    { t: '00:00', hour: 0, demand: 5.0, pv: 0.0, gridImport: 5.0, batteryCharge: 0.0, batteryDischarge: 0.0, soc: 5.0 },
    { t: '01:00', hour: 1, demand: 4.5, pv: 1.0, gridImport: 2.0, batteryCharge: 0.0, batteryDischarge: 1.5, soc: 4.0 },
  ]

  it('renders the engine dispatch result chart with net grid and battery lines', () => {
    render(<OptimizationDispatchChart data={dispatchData} />)
    expect(screen.getByText('Engine dispatch result')).toBeTruthy()
    expect(screen.getByTestId('echarts')).toBeTruthy()

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    const names = option.series.map((s: { name: string }) => s.name)
    expect(names).toEqual(['PV generation', 'Base load', 'Grid', 'Battery', 'SoE'])
    // Battery is one net line: + charging, − discharging (hour 1 discharges 1.5 kW).
    const battery = option.series.find((s: { name: string }) => s.name === 'Battery')
    expect(battery.data.some(([, y]: [number, number | null]) => y === -1.5)).toBe(true)

    for (const name of names) {
      expect(screen.getByRole('button', { name: `Toggle ${name} visibility` })).toBeTruthy()
    }
  })

  it('leaves out a battery-state line the rows never carry', () => {
    render(<OptimizationDispatchChart data={dispatchData.map(({ soc: _soc, ...row }) => row)} />)
    expect(screen.queryByRole('button', { name: 'Toggle SoE visibility' })).toBeNull()
  })

  it('renders no dispatch data fallback when empty', () => {
    render(<OptimizationDispatchChart data={[]} />)
    expect(screen.getByText('No dispatch data available')).toBeTruthy()
  })
})

describe('AggregatorSubstationChart', () => {
  const aggData = [
    { t: '00:00', timeStep: 0, substationImport: 12.0, substationExport: 0.0, netLoad: 12.0, wholesalePrice: 0.15, retailTariffImp: 0.22, retailTariffExp: 0.17 },
    { t: '01:00', timeStep: 1, substationImport: 8.0, substationExport: 2.0, netLoad: 6.0, wholesalePrice: 0.12, retailTariffImp: 0.22, retailTariffExp: 0.17 },
  ]

  it('renders the aggregator substation chart card and series', () => {
    render(<AggregatorSubstationChart data={aggData} />)
    expect(screen.getByText('Aggregator substation & market dispatch')).toBeTruthy()
    expect(screen.getByText('Aggregator level')).toBeTruthy()
    expect(screen.getByTestId('echarts')).toBeTruthy()

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    const names = option.series.map((s: { name: string }) => s.name)
    expect(names).toEqual(['Substation', 'Wholesale price', 'Retail tariff (imp)', 'Retail tariff (exp)'])
    // One net substation line, taken from netLoad (hour 1: 8 import − 2 export = 6).
    const substation = option.series.find((s: { name: string }) => s.name === 'Substation')
    expect(substation.data.some(([, y]: [number, number | null]) => y === 6)).toBe(true)

    for (const name of names) {
      expect(screen.getByRole('button', { name: `Toggle ${name} visibility` })).toBeTruthy()
    }
  })
})

describe('BuildingDispatchChart', () => {
  const bldData = {
    Building_1: [
      { t: '00:00', timeStep: 0, demand: 3.5, pv: 0.0, batteryCharge: 1.0, batteryDischarge: 0.0, soc: 0.4, soe: 4.0, gridImport: 4.5, gridExport: 0.0, netLoad: 4.5 },
      { t: '01:00', timeStep: 1, demand: 2.8, pv: 0.5, batteryCharge: 0.0, batteryDischarge: 1.0, soc: 0.3, soe: 3.0, gridImport: 1.3, gridExport: 0.0, netLoad: 1.3 },
    ],
    Building_2: [
      { t: '00:00', timeStep: 0, demand: 2.0, pv: 0.0, batteryCharge: 0.5, batteryDischarge: 0.0, soc: 0.5, soe: 5.0, gridImport: 2.5, gridExport: 0.0, netLoad: 2.5 },
    ],
  }

  it('renders interactive building dispatch chart with building switcher', () => {
    render(<BuildingDispatchChart buildingData={bldData} buildingNames={['Building_1', 'Building_2']} />)
    expect(screen.getByText('Building dispatch')).toBeTruthy()
    expect(screen.getByRole('combobox', { name: /select building/i })).toHaveTextContent('Building_1')
    expect(screen.getByTestId('echarts')).toBeTruthy()

    const option = JSON.parse(screen.getByTestId('echarts').getAttribute('data-option') ?? '{}')
    const names = option.series.map((s: { name: string }) => s.name)
    expect(names).toEqual(['PV generation', 'Base load', 'Grid', 'Battery', 'SoC', 'SoE'])

    for (const name of names) {
      expect(screen.getByRole('button', { name: `Toggle ${name} visibility` })).toBeTruthy()
    }
  })
})
