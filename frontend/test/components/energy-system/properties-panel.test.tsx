import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { PropertiesPanel } from '@/components/energy-system/properties-panel'
import type { NodeState } from '@/components/energy-system/types'

function makeState(overrides: Partial<NodeState> = {}): NodeState {
  return {
    enabled: true,
    capacity_kw: 0,
    efficiency: 1,
    storage_kwh: 0,
    description: '',
    label: '',
    pv_factor: 1,
    battery_scale: 1,
    battery_rate: 0,
    battery_use: 100,
    soc_min: 20,
    soc_max: 90,
    initial_soc: 50,
    end_soc: 50,
    ramp_rate_kw: 0,
    cycle_limit_per_day: 1,
    charge_efficiency: 95,
    discharge_efficiency: 95,
    power_contract_kw: 0,
    ...overrides,
  }
}

describe('PropertiesPanel uploads', () => {
  it('shows the persisted PV filename and uploads a replacement CSV through the PV hook', async () => {
    const handleUpload = vi.fn().mockResolvedValue(undefined)

    render(
      <PropertiesPanel
        nodeId="pv"
        nodeKind="pvNode"
        nodeLabel="Photovoltaic"
        state={makeState({ pv_file_name: 'stored-production.csv' })}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
        onUploadFile={handleUpload}
      />,
    )

    expect(screen.getByRole('button', { name: /stored-production\.csv/i })).toBeInTheDocument()

    const input = screen.getByLabelText('PV File') as HTMLInputElement
    const file = new File(['Timestamp,production\n01/01/2021 00:00,0\n'], 'replacement.csv', {
      type: 'text/csv',
    })

    fireEvent.change(input, {
      target: { files: [file] },
    })

    await waitFor(() => {
      expect(handleUpload).toHaveBeenCalledWith('pv', 'pv', file)
    })
  })
})
