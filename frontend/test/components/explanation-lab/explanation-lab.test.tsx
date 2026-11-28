import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { ExplanationLab } from '@/components/explanation-lab/explanation-lab'
import { QualityPanel } from '@/components/explanation-lab/quality-panel'
import { getExplanationBlock, triggerExplanation } from '@/lib/api/experiment-explanations'
import { ApiError } from '@/lib/api/core'
import type { ExplanationArtifact, ExplanationBlock } from '@/types/explanation-artifact'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'fake-token' } }, status: 'authenticated' }),
}))

// EnergyTimeSeriesChart / EChartsBase bind zrender events once the chart is ready.
vi.mock('echarts', () => ({
  init: vi.fn(() => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
    on: vi.fn(),
    off: vi.fn(),
    getZr: vi.fn(() => ({ on: vi.fn(), off: vi.fn() })),
    getDom: vi.fn(() => document.createElement('div')),
    isDisposed: vi.fn(() => false),
  })),
}))

// 48 validation hours from Fri 29 Aug 2025: 24 weekday + 24 weekend hours, all in summer.
// Errors are 2 on Friday and 6 on Saturday, so weekend MAE (6) differs from the global MAE (4).
const series = Array.from({ length: 48 }, (_, i) => ({
  t: `D${Math.floor(i / 24) + 1} ${String(i % 24).padStart(2, '0')}:00`,
  timestamp: `2025-08-${29 + Math.floor(i / 24)}T${String(i % 24).padStart(2, '0')}:00:00`,
  hour: i % 24,
  actual: 100,
  forecasted: i < 24 ? 102 : 106,
  error: i < 24 ? 2 : 6,
}))

function block(block_id: string, units: string, inline_payload: Record<string, unknown>): ExplanationBlock {
  return { id: block_id.length, artifact_id: 10, block_id, kind: block_id, method: 'test', target: 'Realisatie [kWh]', units, scope: 'global', inline_payload, payload_ref: null, quality: null, provenance: {} }
}

const BLOCKS: Record<string, ExplanationBlock> = {
  residuals: block('residuals', 'kWh', {
    series,
    summary: { mae: 4, rmse: 4.47, mean_error: 4, max_abs_error: 6 },
    by_hour: Array.from({ length: 24 }, (_, h) => ({ hour: h, mae: 4, mean_error: 4 })),
    baseline: null,
  }),
  uncertainty: block('uncertainty', 'kWh', {
    series: series.map(p => ({ t: p.t, timestamp: p.timestamp, p10: 95, p50: p.forecasted, p90: 105, actual: p.actual })),
    summary: { mean_interval_width: 10, coverage_p10_p90: 1 },
  }),
  driver_ranking: block('driver_ranking', 'correlation', { features: [{ feature: 'temperature_2m', importance: 0.95 }] }),
  feature_time_attribution: block('feature_time_attribution', 'correlation', { features: ['temperature_2m'], hours: [0], matrix: [[0.95]] }),
}

vi.mock('@/lib/api/experiment-explanations', () => ({
  getExplanationBlock: vi.fn(),
  triggerExplanation: vi.fn(),
}))

const artifact: ExplanationArtifact = {
  id: 10,
  experiment_id: 1,
  workspace_id: 1,
  workload: 'forecasting',
  target: 'Realisatie [kWh]',
  scope: 'global',
  provider: 'temporal_perturbation',
  method_version: '1.0',
  status: 'ready',
  version: 1,
  error: null,
  quality_summary: {
    mae: { value: 4, direction: 'lower_is_better' },
    coverage_p10_p90: { value: 0.61, direction: 'higher_is_better' },
  },
  created_at: '2026-09-01T00:00:00Z',
}

beforeEach(() => {
  vi.mocked(getExplanationBlock).mockReset().mockImplementation(async (_id, blockId) => {
    if (BLOCKS[blockId]) return BLOCKS[blockId]
    throw new ApiError(404, { detail: 'Block not found' })
  })
  vi.mocked(triggerExplanation).mockReset()
})

describe('ExplanationLab', () => {
  it('requests each evidence block once for all modules of the lab', async () => {
    render(<ExplanationLab artifacts={[artifact]} experimentId={1} />)
    await screen.findByText(/temperature 2m is the input most associated/)

    const perBlock = vi.mocked(getExplanationBlock).mock.calls.reduce<Record<string, number>>((acc, [, id]) => ({ ...acc, [id]: (acc[id] ?? 0) + 1 }), {})
    expect(perBlock).toEqual({ driver_ranking: 1, residuals: 1, uncertainty: 1, feature_time_attribution: 1, sensitivity: 1 })
  })

  it('Recompute forces a new version and refreshes through onGenerate', async () => {
    vi.mocked(triggerExplanation).mockResolvedValue({ artifact_id: 11, status: 'ready', version: 2 })
    const onGenerate = vi.fn(async () => {})
    render(<ExplanationLab artifacts={[artifact]} experimentId={7} onGenerate={onGenerate} />)

    fireEvent.click(screen.getByRole('button', { name: 'Recompute' }))

    await waitFor(() => expect(onGenerate).toHaveBeenCalledTimes(1))
    expect(triggerExplanation).toHaveBeenCalledWith(7, 'fake-token', true)
  })

  it('Recompute reports a failed explanation job instead of failing silently', async () => {
    vi.mocked(triggerExplanation).mockResolvedValue({ artifact_id: 11, status: 'failed', version: 2, error: 'no forecast rows' })
    const onGenerate = vi.fn(async () => {})
    render(<ExplanationLab artifacts={[artifact]} experimentId={7} onGenerate={onGenerate} />)

    fireEvent.click(screen.getByRole('button', { name: 'Recompute' }))

    expect(await screen.findByText('Recompute failed: no forecast rows')).toBeInTheDocument()
    expect(onGenerate).not.toHaveBeenCalled()
  })

  it('cohort filter filters the linked chart and disables cohorts with no hours', async () => {
    render(<ExplanationLab artifacts={[artifact]} experimentId={1} />)
    fireEvent.click(screen.getByRole('radio', { name: 'Expert' }))

    const filter = await screen.findByRole('radiogroup', { name: 'Cohort filter' })
    const winter = await within(filter).findByRole('radio', { name: /^Winter/ })
    expect(winter).toBeDisabled()
    expect(winter).toHaveAccessibleDescription('Winter: No validation hours fall in December–February')

    fireEvent.click(within(filter).getByRole('radio', { name: /^Weekends/ }))

    expect(await screen.findByText('Weekends · 24 steps')).toBeInTheDocument()
    expect(screen.getByText('MAE · Weekends').nextElementSibling).toHaveTextContent('6.00 kWh')
  })

  it('guided baseline question says the dataset has no reference forecast instead of inventing one', async () => {
    render(<ExplanationLab artifacts={[artifact]} experimentId={1} />)
    fireEvent.click(screen.getByRole('radio', { name: 'Why vs baseline?' }))

    expect(await screen.findByText(/This dataset has no reference \(baseline\) forecast column/)).toBeInTheDocument()
    expect(screen.queryByText(/press Recompute/)).not.toBeInTheDocument()
  })

  it('guided what-if question asks for a recompute when sensitivity was never computed', async () => {
    render(<ExplanationLab artifacts={[artifact]} experimentId={1} />)
    fireEvent.click(screen.getByRole('radio', { name: 'What if?' }))

    expect(await screen.findByText('Input sensitivity not computed')).toBeInTheDocument()
  })
})

describe('QualityPanel', () => {
  it('shows errors in the target unit and judges coverage against the nominal 80%', () => {
    render(<QualityPanel artifact={artifact} units="kWh" />)

    expect(screen.getByText('4.00 kWh')).toBeInTheDocument()
    expect(screen.getByText('61%')).toBeInTheDocument()
    expect(screen.getByText('Below the nominal 80% — band too narrow')).toBeInTheDocument()
  })
})
