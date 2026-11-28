import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { init } from 'echarts'
import { getExplanationBlock } from '@/lib/api/experiment-explanations'
import { ApiError } from '@/lib/api/core'
import { GuidedAnswer } from '@/components/explanation-lab/guided-answer'
import { DispatchChart, type DispatchPoint } from '@/components/explanation-lab/dispatch-chart'
import type { ExplanationArtifact, ExplanationBlock, ExplanationSelection } from '@/types/explanation-artifact'

vi.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { user: { accessToken: 'fake-token' } },
    status: 'authenticated',
  }),
}))

// Actual backend shapes: objective_decomposition = {components: Record<string,number>, total: number};
// constraint_activity = {constraints: [{name, status, slack}]}; provenance carries solverStatus.
const objectiveBlock: ExplanationBlock = {
  id: 1,
  artifact_id: 39,
  block_id: 'objective_decomposition',
  kind: 'objective_decomposition',
  method: 'optimization_native',
  target: 'default',
  units: 'EUR',
  scope: 'global',
  inline_payload: {
    components: {
      'North Office import margin': 13.075915,
      'North Office export margin': 0.0,
      'South Housing import margin': 0.612941,
      'South Housing export margin': 0.0,
    },
    total: 13.688856,
  },
  payload_ref: null,
  quality: null,
  provenance: { status_name: 'OPTIMAL', mip_gap: 0.0, settings: { episodes_solved: 1 } },
}

const constraintBlock: ExplanationBlock = {
  id: 2,
  artifact_id: 39,
  block_id: 'constraint_activity',
  kind: 'constraint_activity',
  method: 'optimization_native',
  target: 'default',
  units: 'kWh',
  scope: 'global',
  inline_payload: {
    constraints: [
      { name: 'North Office storage min energy', status: 'binding', slack: 0.0 },
      { name: 'North Office storage capacity', status: 'binding', slack: 0.0 },
      { name: 'South Housing storage min energy', status: 'binding', slack: 0.0 },
      { name: 'South Housing storage capacity', status: 'active', slack: 2.659396 },
      { name: 'aggregator grid import limit', status: 'active', slack: 24996.433 },
      { name: 'aggregator grid export limit', status: 'active', slack: 25000.0 },
    ],
  },
  payload_ref: null,
  quality: null,
  provenance: {},
}

const dispatchRows = [
  {
    t: '00:00',
    timeStep: 0,
    demand: 2.7648,
    pv: 0.0,
    gridImport: 11.0593,
    gridExport: 0.0,
    batteryCharge: 0.0,
    batteryDischarge: 0.0,
    netLoad: 11.0593,
  },
  {
    t: '00:15',
    timeStep: 1,
    demand: 3.5137,
    pv: 1.2,
    gridImport: 14.0548,
    gridExport: 0.0,
    batteryCharge: 0.5,
    batteryDischarge: 0.0,
    netLoad: 14.0548,
  },
]

vi.mock('@/lib/api/experiment-explanations', () => ({
  getExplanationBlock: vi.fn(async (_artId: number, blockId: string) => {
    if (blockId === 'objective_decomposition') return objectiveBlock
    if (blockId === 'constraint_activity') return constraintBlock
    return null
  }),
}))

vi.mock('@/lib/api/experiments', () => ({
  getExperiment: vi.fn(async () => ({
    id: 46,
    name: 'Demo: MetaLearn Day-Ahead Aggregator',
    status: 'completed',
    logs: ['[08:30:22] start', '[08:30:26] done'],
    results: {
      chartData: [
        { t: '00:00', netLoad: 11.2814, timeStep: 0, substationExport: 0.0, substationImport: 11.2814 },
      ],
      // Two buildings at 15-minute cadence — must be aggregated, not just the
      // first one, and battery must be discharge − charge.
      buildingChartData: {
        'North Office': dispatchRows,
        'South Housing': [
          { ...dispatchRows[0], demand: 1.0, pv: 0.4, batteryDischarge: 0.8 },
          { ...dispatchRows[1], demand: 0.9, pv: 0.1, batteryDischarge: 0.2 },
        ],
      },
    },
  })),
}))
function createMockChart(setOption = vi.fn()) {
  return {
    setOption,
    resize: vi.fn(),
    dispose: vi.fn(),
    on: vi.fn(),
    getZr: vi.fn(() => ({ on: vi.fn() })),
    getHeight: vi.fn(() => 240),
    getDom: vi.fn(() => document.createElement('div')),
    containPixel: vi.fn(() => true),
    convertToPixel: vi.fn((_: unknown, v: number) => v),
    convertFromPixel: vi.fn((_: unknown, v: number) => v),
    isDisposed: vi.fn(() => false),
  }
}

vi.mock('echarts', () => ({
  init: vi.fn(() => createMockChart()),
}))


const optimisationArtifact: ExplanationArtifact = {
  id: 39,
  experiment_id: 46,
  workspace_id: 1,
  workload: 'optimisation',
  target: 'default',
  scope: 'global',
  provider: 'optimization_native',
  method_version: '1.0',
  status: 'ready',
  version: 2,
  error: null,
  quality_summary: null,
  created_at: new Date().toISOString(),
}

function makeSelection(scope: string): ExplanationSelection {
  return {
    artifactVersion: 2,
    scope,
    target: 'default',
    start: null,
    end: null,
    comparison: null,
    cohort: null,
    mode: 'guided',
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('GuidedOptimisation — real solver-evidence payloads', () => {
  it('drivers question: narrative names top objective component and EUR total', async () => {
    render(<GuidedAnswer selection={makeSelection('drivers')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/North Office import margin contributes the largest share/)).toBeInTheDocument()
    })
    expect(screen.getByText('€13.69')).toBeInTheDocument()
    // Share = 13.075915 / 13.688856 = 96%
    expect(screen.getByText(/96% of €13\.69/)).toBeInTheDocument()
    // Truthful stats — no hardcoded tariff-arbitrage claims.
    expect(screen.getByText('Solver objective')).toBeInTheDocument()
    expect(screen.queryByText('Tariff arbitrage')).not.toBeInTheDocument()
    expect(screen.queryByText('Peak reduction')).not.toBeInTheDocument()
    expect(screen.queryByText('Self-consumption')).not.toBeInTheDocument()
  })

  it('baseline question: binding-constraint narrative with counts and kWh slack stat', async () => {
    render(<GuidedAnswer selection={makeSelection('baseline')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/3 of 6 constraints are binding/)).toBeInTheDocument()
    })
    expect(screen.getByText(/North Office storage min energy — the schedule sits exactly on this limit/)).toBeInTheDocument()
    expect(screen.getByText('Binding constraints')).toBeInTheDocument()
    expect(screen.getByText('0.000 kWh')).toBeInTheDocument()
  })

  it('counterfactual question: solver status and MIP gap from provenance', async () => {
    render(<GuidedAnswer selection={makeSelection('counterfactual')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/status OPTIMAL with a MIP gap of 0\.00e\+0/)).toBeInTheDocument()
    })
    expect(screen.getByText('Solver status')).toBeInTheDocument()
    expect(screen.getAllByText('OPTIMAL').length).toBeGreaterThan(0)
  })

  it('reliability question: bottleneck narrative splits binding vs headroom', async () => {
    render(<GuidedAnswer selection={makeSelection('reliability')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/3 storage or grid limit\(s\) are binding/)).toBeInTheDocument()
    })
    expect(screen.getByText('Headroom limits')).toBeInTheDocument()
    // Largest slack = 25000.0 kWh grid export limit.
    expect(screen.getByText('25000.0 kWh')).toBeInTheDocument()
  })


  it('objective without constraints: still renders objective evidence, constraint stats show —', async () => {
    // Partial evidence: objective block present, constraint block returns null.
    vi.mocked(getExplanationBlock).mockImplementation(async (_artId: number, blockId: string) => {
      if (blockId === 'objective_decomposition') return objectiveBlock
      throw new ApiError(404, { detail: 'Block not found' })
    })

    render(<GuidedAnswer selection={makeSelection('drivers')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/North Office import margin contributes the largest share/)).toBeInTheDocument()
    })
    expect(screen.getByText('€13.69')).toBeInTheDocument()
    // Driver share stat = 13.075915 / 13.688856.
    expect(screen.getByText('96%')).toBeInTheDocument()
  })

  it('constraints without objective: still renders constraint evidence, objective stats show —', async () => {
    vi.mocked(getExplanationBlock).mockImplementation(async (_artId: number, blockId: string) => {
      if (blockId === 'constraint_activity') return constraintBlock
      throw new ApiError(404, { detail: 'Block not found' })
    })

    render(<GuidedAnswer selection={makeSelection('baseline')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/3 of 6 constraints are binding/)).toBeInTheDocument()
    })
    expect(screen.getByText('0.000 kWh')).toBeInTheDocument()
  })

  it('legacy explicit-empty blocks (200 with empty payloads): no €0.00 fabrication', async () => {
    // Legacy optimisation runs return non-null blocks with empty payloads
    // instead of 404s — backend service.py emits {components:{}, total:0.0}
    // and {constraints:[]}. These must say the evidence was never recorded.
    vi.mocked(getExplanationBlock).mockImplementation(async (_artId: number, blockId: string) => {
      if (blockId === 'objective_decomposition') {
        return { ...objectiveBlock, inline_payload: { components: {}, total: 0.0 } }
      }
      if (blockId === 'constraint_activity') {
        return { ...constraintBlock, inline_payload: { constraints: [] } }
      }
      throw new ApiError(404, { detail: 'Block not found' })
    })

    render(<GuidedAnswer selection={makeSelection('drivers')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/No solver objective evidence was recorded for this run/)).toBeInTheDocument()
    })
    expect(screen.queryByText('€0.00')).not.toBeInTheDocument()
    // No key numbers at all — the card states that solver evidence was not recorded.
    expect(screen.getByText('Solver evidence not recorded')).toBeInTheDocument()
    expect(screen.queryByText('Solver objective')).not.toBeInTheDocument()
  })

  it('absent blocks (404): says the evidence was not recorded instead of €0 fabrication', async () => {
    vi.mocked(getExplanationBlock).mockRejectedValue(new ApiError(404, { detail: 'Block not found' }))

    render(<GuidedAnswer selection={makeSelection('drivers')} artifact={optimisationArtifact} experimentId={46} />)

    await waitFor(() => {
      expect(screen.getByText(/No solver objective evidence was recorded for this run/)).toBeInTheDocument()
    })
    expect(screen.queryByText('€0.00')).not.toBeInTheDocument()
    expect(screen.queryByText(/No binding constraints identified/)).not.toBeInTheDocument()
  })
})

describe('DispatchChart — aggregated building series', () => {
  it('plots battery as one net line (+ charging, − discharging) next to demand, PV and grid import', async () => {
    const setOption = vi.fn()
    vi.mocked(init).mockReset().mockReturnValue(createMockChart(setOption) as never)

    const points: DispatchPoint[] = [
      // battery net = 0.8 discharge − 0 charge = +0.8
      { t: '00:00', demand: 3.7648, pv: 0.4, gridImport: 11.0593, battery: 0.8 },
      // battery net = 0.2 discharge − 0.5 charge = −0.3
      { t: '00:15', demand: 4.4137, pv: 1.3, gridImport: 14.0548, battery: -0.3 },
    ]
    render(<DispatchChart data={points} height={200} />)

    await waitFor(() => {
      expect(setOption).toHaveBeenCalled()
    })

    expect(screen.getByRole('button', { name: 'Toggle Demand visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle PV visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Grid import visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Battery visibility' })).toBeInTheDocument()

    const option = setOption.mock.calls[0][0] as {
      series: Array<{ name: string; id: string; data: Array<[number, number]> }>
    }
    const byName = Object.fromEntries(
      option.series.map((s) => [s.name, s.data.map((pt) => pt[1])]),
    )
    expect(byName['Demand']).toContain(3.7648)
    expect(byName['Demand']).toContain(4.4137)
    expect(byName['PV']).toContain(0.4)
    expect(byName['PV']).toContain(1.3)
    expect(byName['Grid import']).toContain(11.0593)
    expect(byName['Grid import']).toContain(14.0548)
    // `battery` is + discharging; the net line is + charging, so 0.8 discharge → −0.8 and 0.3 charge → +0.3.
    expect(byName['Battery']).toContain(-0.8)
    expect(byName['Battery']).toContain(0.3)
  })
})

describe('GuidedOptimisation — aggregated dispatch across buildings', () => {
  it('dispatch profile aggregates all buildings and nets battery', async () => {
    const setOption = vi.fn()
    vi.mocked(init).mockReset().mockReturnValue(createMockChart(setOption) as never)

    render(<GuidedAnswer selection={makeSelection('drivers')} artifact={optimisationArtifact} experimentId={46} />)

    // Dispatch evidence is collapsed by default — expand it, then the chart mounts.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Dispatch schedule \(24 h\)/ })).toBeInTheDocument()
    })
    fireEvent.click(screen.getByRole('button', { name: /Dispatch schedule \(24 h\)/ }))
    await waitFor(() => {
      expect(setOption).toHaveBeenCalled()
    })

    expect(screen.getByRole('button', { name: 'Toggle Demand visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle PV visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Grid import visibility' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Toggle Battery visibility' })).toBeInTheDocument()

    const option = setOption.mock.calls[0][0] as {
      series: Array<{ name: string; id: string; data: Array<[number, number]> }>
    }
    const byName = Object.fromEntries(
      option.series.map((s) => [s.name, s.data.map((pt) => pt[1])]),
    )
    // demand: (2.7648 + 1.0), (3.5137 + 0.9)
    expect(byName['Demand']).toContain(3.7648)
    expect(byName['Demand']).toContain(4.4137)
    // pv: (0 + 0.4), (1.2 + 0.1)
    expect(byName['PV']).toContain(0.4)
    expect(byName['PV']).toContain(1.3)
    // grid import sums both buildings: (11.0593×2), (14.0548×2)
    expect(byName['Grid import']).toContain(22.1186)
    expect(byName['Grid import']).toContain(28.1096)
    // Net battery per step (+ charging): step0 discharges 0.8 → −0.8; step1 charges 0.8 → +0.8.
    expect(byName['Battery']).toContain(-0.8)
    expect(byName['Battery']).toContain(0.8)
  })
})
