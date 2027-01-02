import { fireEvent, render, screen, waitFor, act } from '@testing-library/react'
import { describe, expect, it, vi, beforeEach } from 'vitest'

import { ConfigParamsSection } from '@/components/settings/config-params-section'
import * as apiModule from '@/lib/api'

const toast = vi.fn()

vi.mock('@/components/ui', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useToast: () => ({ toast }),
}))

vi.mock('@/lib/api', () => ({
  getConfigParams: vi.fn(),
  updateConfigParam: vi.fn(),
  deleteConfigParam: vi.fn(),
}))

const mockConfigParams = [
  {
    id: 1,
    scope: 'workspace',
    scope_id: 1,
    key: 'billing.enabled',
    value_json: true,
    description: 'Enable billing features',
    updated_by: 1,
    updated_at: '2026-08-20T10:00:00Z',
  },
  {
    id: 2,
    scope: 'workspace',
    scope_id: 1,
    key: 'billing.auto_invoice',
    value_json: false,
    description: 'Auto-generate invoices',
    updated_by: 1,
    updated_at: '2026-08-20T10:00:00Z',
  },
]

describe('ConfigParamsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders configuration parameters', async () => {
    vi.mocked(apiModule.getConfigParams).mockResolvedValue(mockConfigParams)

    await act(async () => {
      render(<ConfigParamsSection token="token" workspaceId={1} />)
    })

    await waitFor(() => {
      expect(screen.getByText('Configuration parameters')).toBeInTheDocument()
      expect(screen.getByText('enabled')).toBeInTheDocument()
      expect(screen.getByText('auto_invoice')).toBeInTheDocument()
    })
  })

  it('handles boolean toggle correctly', async () => {
    vi.mocked(apiModule.getConfigParams).mockResolvedValue(mockConfigParams)
    vi.mocked(apiModule.updateConfigParam).mockResolvedValue({ ...mockConfigParams[0], value_json: false })

    await act(async () => {
      render(<ConfigParamsSection token="token" workspaceId={1} />)
    })

    await waitFor(() => {
      const toggleButton = screen.getByRole('switch', { name: 'Toggle enabled' })
      fireEvent.click(toggleButton)
      
      expect(apiModule.updateConfigParam).toHaveBeenCalledWith(
        'token', 
        'billing.enabled', 
        false, 
        'workspace', 
        1
      )
    })
  })

  it('shows error when API call fails', async () => {
    vi.mocked(apiModule.getConfigParams).mockResolvedValue(mockConfigParams)
    vi.mocked(apiModule.updateConfigParam).mockRejectedValue(new Error('Update failed'))

    await act(async () => {
      render(<ConfigParamsSection token="token" workspaceId={1} />)
    })

    fireEvent.click(await screen.findByRole('switch', { name: 'Toggle enabled' }))

    await waitFor(() => {
      expect(toast).toHaveBeenCalledWith('error', 'Update failed')
    })
  })

  it('removes the override when its value is left blank', async () => {
    vi.mocked(apiModule.getConfigParams).mockResolvedValue([
      { ...mockConfigParams[0], key: 'tariffs.flat_import_eur_kwh', value_json: 0.25 },
    ])
    vi.mocked(apiModule.deleteConfigParam).mockResolvedValue(null)
    render(<ConfigParamsSection token="token" workspaceId={1} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Edit flat_import_eur_kwh' }))
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Edit flat_import_eur_kwh' }), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm edit' }))

    expect(await screen.findByText('No workspace overrides')).toBeInTheDocument()
    expect(apiModule.deleteConfigParam).toHaveBeenCalledWith('token', 'tariffs.flat_import_eur_kwh', 'workspace', 1)
    expect(apiModule.updateConfigParam).not.toHaveBeenCalled()
  })

  it('handles workspace not selected', async () => {
    await act(async () => {
      render(<ConfigParamsSection token="token" workspaceId={null} />)
    })

    await waitFor(() => {
      expect(screen.getByText('Select a workspace to view and edit configuration parameters.')).toBeInTheDocument()
    })
  })
})