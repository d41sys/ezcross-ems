import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { CodeBlock } from './code-block'

const meta: Meta<typeof CodeBlock> = {
  title: 'Components/CodeBlock',
  component: CodeBlock,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof CodeBlock>

const SAMPLE_JSON = `{
  "experimentId": "exp-bess-flex-042",
  "status": "converged",
  "dispatchPlan": {
    "batteryCapacityKwh": 500,
    "initialSoc": 0.35,
    "targetSoc": 0.85,
    "peakReductionPct": 18.4,
    "annualSavingsEur": 14250.0
  },
  "validation": {
    "rmse": 0.038,
    "mae": 0.024,
    "r2": 0.941
  }
}`

const SAMPLE_BASH = `curl -X POST https://api.digires.io/v1/simulations/dispatch \\
  -H "Authorization: Bearer dgr_live_9f81a7b2" \\
  -H "Content-Type: application/json" \\
  -d '{
    "assetId": "bess-substation-nord",
    "horizonHours": 24,
    "gridTariffEurMwh": 68.50
  }'`

const SAMPLE_PYTHON = `import numpy as np
from digires.models import BatteryStorage, DistrictGrid

def optimize_dispatch(demand_kwh: np.ndarray, solar_pv_kwh: np.ndarray) -> dict:
    """Compute 24h optimal battery state-of-charge trajectory."""
    net_load = demand_kwh - solar_pv_kwh
    bess = BatteryStorage(capacity_kwh=500, max_charge_rate_kw=125)
    result = bess.solve_milp(net_load, tariff_curve="nl_day_ahead_2026")
    return {
        "curtailed_kwh": result.curtailment.sum(),
        "peak_shaved_kw": result.peak_reduction_kw,
    }`

const SAMPLE_TS = `import { type DispatchResult, calculateFlexibility } from '@/lib/energy/dispatch'

export async function runScenario(scenarioId: string): Promise<DispatchResult> {
  const dataset = await fetchLoadProfile(scenarioId)
  const peakDemandKw = 420.5
  return calculateFlexibility({
    peakDemandKw,
    solarCapacityKw: 250,
    heatPumpFlexibilityRatio: 0.28,
  })
}`

export const Default: Story = {
  args: {
    language: 'json',
    code: SAMPLE_JSON,
    filename: 'dispatch-result.json',
    dots: true,
    footer: ['JSON', '24 lines', 'UTF-8', 'Converged in 1.4s'],
  },
}

export const TabbedLanguages: Story = {
  render: () => (
    <div className="max-w-2xl">
      <CodeBlock
        dots
        tabs={[
          {
            label: 'cURL',
            language: 'bash',
            code: SAMPLE_BASH,
            footer: 'Bash · REST API · v1/simulations',
          },
          {
            label: 'Python',
            language: 'python',
            code: SAMPLE_PYTHON,
            footer: 'Python 3.11 · SciPy + NumPy solver',
          },
          {
            label: 'TypeScript',
            language: 'ts',
            code: SAMPLE_TS,
            footer: 'TypeScript 5.4 · Frontend SDK',
          },
          {
            label: 'Results (JSON)',
            language: 'json',
            code: SAMPLE_JSON,
            footer: 'JSON · 200 OK Response',
          },
        ]}
      />
    </div>
  ),
}

export const TerminalBash: Story = {
  args: {
    language: 'bash',
    code: SAMPLE_BASH,
    dots: true,
    filename: 'terminal',
    footer: 'Terminal session · bash 5.2',
  },
}

export const PythonScript: Story = {
  args: {
    language: 'python',
    code: SAMPLE_PYTHON,
    filename: 'optimizer.py',
    dots: true,
    footer: ['Python', 'UTF-8', '24h Horizon'],
  },
}

export const WithoutCopy: Story = {
  args: {
    language: 'json',
    code: SAMPLE_JSON,
    filename: 'read-only-config.json',
    copyable: false,
    dots: true,
    footer: 'Copy disabled',
  },
}

export const CompactNoHeaderDots: Story = {
  args: {
    language: 'json',
    code: SAMPLE_JSON,
    dots: false,
    filename: 'compact.json',
  },
}
