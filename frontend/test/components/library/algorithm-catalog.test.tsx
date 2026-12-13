import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AlgorithmCatalog } from '@/components/library/algorithm-catalog'

const getEngines = vi.fn()
const getAlgorithms = vi.fn()

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('@/lib/api/experiments', () => ({
  getEngines: (...args: unknown[]) => getEngines(...args),
  getAlgorithms: (...args: unknown[]) => getAlgorithms(...args),
}))

const start = { href: '/forecasting/new', label: 'New forecast' }

function renderCatalog() {
  render(<AlgorithmCatalog service="forecasting" title="Forecasting algorithms" description="Offered by each engine." start={start} />)
}

describe('AlgorithmCatalog', () => {
  beforeEach(() => {
    getEngines.mockReset()
    getAlgorithms.mockReset()
  })

  it('lists each engine\'s algorithms for the service and leaves out engines that offer none', async () => {
    getEngines.mockResolvedValue([
      { id: 'native', name: 'Native engine', description: 'Built in', licenseStatus: null },
      { id: 'other', name: 'Empty engine', description: '', licenseStatus: null },
    ])
    getAlgorithms.mockImplementation(async (engineId: string) =>
      engineId === 'native' ? [{ id: 'tide', name: 'TiDE', description: 'Dense encoder', service: 'forecasting' }] : [],
    )
    renderCatalog()

    const section = await screen.findByRole('region', { name: 'Native engine' })
    expect(within(section).getByText('TiDE')).toBeInTheDocument()
    expect(within(section).getByText('Dense encoder')).toBeInTheDocument()
    expect(screen.queryByText('Empty engine')).not.toBeInTheDocument()
    expect(getAlgorithms).toHaveBeenCalledWith('native', 'forecasting', 'token')
    expect(screen.getByRole('link', { name: 'New forecast' })).toHaveAttribute('href', '/forecasting/new')
  })

  it('says so when one engine\'s algorithms cannot be read, and still lists the others', async () => {
    let cloudFails = true
    getEngines.mockResolvedValue([
      { id: 'native', name: 'Native engine', description: '', licenseStatus: null },
      { id: 'cloud', name: 'Cloud engine', description: '', licenseStatus: 'unlicensed' },
    ])
    getAlgorithms.mockImplementation(async (engineId: string) => {
      if (engineId === 'cloud' && cloudFails) throw new Error('down')
      if (engineId === 'cloud') return [{ id: 'cloud-fast', name: 'CloudFast', description: '', service: 'forecasting' }]
      return [{ id: 'tide', name: 'TiDE', description: '', service: 'forecasting' }]
    })
    renderCatalog()

    expect(await screen.findByText('The algorithms of Cloud engine could not be loaded.')).toBeInTheDocument()
    expect(screen.getByText(/Failed to load algorithms from Cloud engine/i)).toBeInTheDocument()
    expect(screen.getByText('TiDE')).toBeInTheDocument()

    cloudFails = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('CloudFast')).toBeInTheDocument()
  })

  it('shows an error when the engines cannot be read', async () => {
    getEngines.mockRejectedValue(new Error('down'))
    renderCatalog()

    expect(await screen.findByText('Failed to load algorithms.')).toBeInTheDocument()
  })
})
