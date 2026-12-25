import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type * as LibApi from '@/lib/api'
import { listEnvironmentSimulations } from '@/lib/api'
import type { EnvironmentSimulationResponse } from '@/lib/api/generated/contract'
import { DeleteTargetDialog, type DeleteTarget } from '@/components/energy-system/delete-target-dialog'

vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof LibApi>('@/lib/api')),
  listEnvironmentSimulations: vi.fn(),
}))

const sims = [
  { id: 1, building_id: 7, lec_id: null },
  { id: 2, building_id: 7, lec_id: null },
  { id: 3, building_id: 8, lec_id: null },
  { id: 4, building_id: null, lec_id: 7 },
] as EnvironmentSimulationResponse[]

function open(kind: DeleteTarget['kind']) {
  const onConfirm = vi.fn().mockResolvedValue(undefined)
  const onClose = vi.fn()
  const target = { kind, id: 7, name: 'North' }
  render(<DeleteTargetDialog envId={5} token="t" target={target} onClose={onClose} onConfirm={onConfirm} />)
  return { onConfirm, onClose }
}

describe('DeleteTargetDialog', () => {
  beforeEach(() => {
    vi.mocked(listEnvironmentSimulations).mockReset()
  })

  it.each([
    ['building', '2 experiments are deleted'],
    ['community', '1 experiment is deleted'],
    ['environment', '4 experiments are deleted'],
  ] as const)('counts the experiments a %s takes with it', async (kind, sentence) => {
    vi.mocked(listEnvironmentSimulations).mockResolvedValue(sims)
    open(kind)
    expect(await screen.findByText(new RegExp(sentence))).toBeInTheDocument()
  })

  it('cannot be confirmed before the count is known', async () => {
    let resolve = (_: EnvironmentSimulationResponse[]) => {}
    vi.mocked(listEnvironmentSimulations).mockReturnValue(new Promise((done) => { resolve = done }))
    const { onConfirm, onClose } = open('building')
    const button = screen.getByRole('button', { name: 'Delete building' })
    expect(button).toBeDisabled()
    resolve(sims)
    await waitFor(() => expect(button).toBeEnabled())
    expect(onConfirm).not.toHaveBeenCalled()
    fireEvent.click(button)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['the list fails', () => Promise.reject(new Error('offline'))],
    ['the list is cut off', () => Promise.resolve(Array.from({ length: 1000 }, () => sims[2]))],
  ])('does not claim a number when %s', async (_, response) => {
    vi.mocked(listEnvironmentSimulations).mockImplementation(response)
    open('building')
    expect(await screen.findByText(/could not be counted/)).toBeInTheDocument()
  })
})
