import { render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { CompareExperimentsClient } from '@/app/(dashboard)/experiments/compare/compare-experiments-client'
import * as api from '@/lib/api/experiments'
import type { Experiment, ExperimentResults } from '@/lib/api/experiments'

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams('ids=1,2'),
}))

const FLAT = { source: 'flat', importEurPerKwh: 0.25, exportEurPerKwh: 0.08 } as const

const experiment = (id: number, metrics: Record<string, number>, energyPrices?: ExperimentResults['energyPrices']) =>
  ({ id, name: `Run ${id}`, algorithmIds: ['lstm'], results: { metrics, energyPrices } }) as unknown as Experiment

const cells = async (metric: string) => {
  const row = (await screen.findByText(metric)).closest('tr')!
  return within(row).getAllByRole('cell').slice(1).map((cell) => cell.textContent)
}
const starred = async (metric: string) => (await cells(metric)).map((text) => text?.includes('★'))

it('marks the best value of each metric and says how far the other is from it', async () => {
  const runs = [
    experiment(1, { smape: 5, wape: 4, grid_import_kwh: 100, mae: 0, r2: 0.9, rmse: 2, total_cost_eur: 100, coverage: 0.8, crps: 1 }),
    experiment(2, { smape: 10, wape: 8, grid_import_kwh: 150, mae: 3, r2: 0.6, total_cost_eur: 300, coverage: 1, crps: 1 }),
  ]
  vi.spyOn(api, 'getExperiment').mockImplementation(async (id) => runs[id - 1])

  render(<CompareExperimentsClient token="token" />)

  for (const metric of ['sMAPE %', 'WAPE %', 'Grid import kWh', 'MAE', 'R²']) {
    expect(await starred(metric), metric).toEqual([true, false])
  }
  // A band that covers everything is not better than one near its target.
  expect(await cells('Coverage %')).toEqual(['80.0000', '100.0000'])
  expect(await starred('CRPS')).toEqual([true, true])
  expect((await cells('sMAPE %'))[1]).toContain('+100.0%')
  // Nothing can be told as a share of 0.
  expect((await cells('MAE'))[1]).not.toContain('%')
  // The second run reported no RMSE.
  expect((await cells('RMSE'))[1]).toBe('—')
})

it.each([
  ['the same prices', FLAT, FLAT, [true, false]],
  ['another price to sell at', FLAT, { ...FLAT, exportEurPerKwh: 0.1 }, [false, false]],
  ['a price file', FLAT, { ...FLAT, source: 'file' as const }, [false, false]],
  ['a run from before prices were kept', FLAT, undefined, [false, false]],
  ['only such runs', undefined, undefined, [false, false]],
])('marks the lowest energy cost only when the runs had the same prices: %s', async (_, first, second, marks) => {
  const runs = [experiment(1, { total_cost_eur: 100 }, first), experiment(2, { total_cost_eur: 300 }, second)]
  vi.spyOn(api, 'getExperiment').mockImplementation(async (id) => runs[id - 1])

  render(<CompareExperimentsClient token="token" />)

  expect(await starred('Energy cost €')).toEqual(marks)
  expect(screen.queryAllByText(/no energy cost is marked/)).toHaveLength(marks[0] ? 0 : 1)
})
