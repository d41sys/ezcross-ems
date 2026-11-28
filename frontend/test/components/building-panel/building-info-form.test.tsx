import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { BuildingInfoForm, joinAddress, splitAddress } from '@/components/building-panel/building-info-form'
import type { BuildingInfoState } from '@/types/environment-metadata'

const buildingInfo: BuildingInfoState = {
  name: 'Library',
  groupBuildingId: '3',
  address: 'Main street 1',
  useThermalDemand: true,
  parameterFileName: 'building.csv',
  weatherAddress: 'De Bilt',
  retrofitPackage: 'Basecase',
  retrofitParameters: '5.25,3.5,1.43,0.5',
}

describe('BuildingInfoForm', () => {
  it('edits a field and reports the whole merged state', () => {
    const onChange = vi.fn()
    render(<BuildingInfoForm buildingInfo={buildingInfo} onChange={onChange} />)

    fireEvent.change(screen.getByLabelText('Building name'), { target: { value: 'Town hall' } })

    expect(onChange).toHaveBeenCalledWith({ ...buildingInfo, name: 'Town hall' })
  })

  it('edits each retrofit parameter on its own and keeps the stored comma order', () => {
    const onChange = vi.fn()
    render(<BuildingInfoForm buildingInfo={buildingInfo} onChange={onChange} />)

    expect(screen.getByLabelText(/REXT/)).toHaveValue(5.25)
    fireEvent.change(screen.getByLabelText(/UWIN/), { target: { value: '1.1' } })

    expect(onChange).toHaveBeenCalledWith({ ...buildingInfo, retrofitParameters: '5.25,3.5,1.1,0.5' })
  })

  it('splits the address into street & city and postal code and saves them as one value', () => {
    const onChange = vi.fn()
    render(
      <BuildingInfoForm
        buildingInfo={{ ...buildingInfo, address: 'Buiksloterweg 12\n1031 CC Amsterdam' }}
        onChange={onChange}
      />,
    )

    expect(screen.getByLabelText('Street & city')).toHaveValue('Buiksloterweg 12, Amsterdam')
    expect(screen.getByLabelText('Postal code')).toHaveValue('1031 CC')
    fireEvent.change(screen.getByLabelText('Postal code'), { target: { value: '1031 KN' } })

    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ address: 'Buiksloterweg 12, 1031 KN Amsterdam' }))
  })

  it('round-trips NL, SE and BE postal codes through the stored address', () => {
    for (const address of ['Buiksloterweg 12, 1031 CC Amsterdam', 'Drottninggatan 5, 113 51 Stockholm', 'Kerkstraat 20, 9000 Gent']) {
      expect(joinAddress(splitAddress(address))).toBe(address)
    }
    expect(splitAddress('Main street 1')).toEqual({ streetCity: 'Main street 1', postalCode: '' })
  })

  it('offers the building group only when there are sibling buildings', () => {
    const { rerender } = render(
      <BuildingInfoForm buildingInfo={buildingInfo} onChange={vi.fn()} />,
    )
    expect(screen.queryByRole('combobox', { name: 'Building group' })).not.toBeInTheDocument()

    rerender(
      <BuildingInfoForm
        buildingInfo={buildingInfo}
        onChange={vi.fn()}
        buildings={[{ id: 3, name: 'Library' }]}
      />,
    )
    expect(screen.getByRole('combobox', { name: 'Building group' })).toBeInTheDocument()
  })
})
