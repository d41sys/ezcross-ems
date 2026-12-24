import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import {
  ADVANCED_SIMULATION_PARAMETERS,
  BASE_SIMULATION_PARAMETERS,
  DEFAULT_SIMULATION_DRAFT,
  DashboardCreateScenarioModal,
} from '@/components/dashboard/dashboard-create-scenario-modal'

describe('DashboardCreateScenarioModal', () => {
  it('extracts base and advanced simulation parameters as reusable metadata', () => {
    expect(BASE_SIMULATION_PARAMETERS.map((parameter) => parameter.key)).toEqual([
      'description',
      'year',
      'isThermal',
      'retrofitPackage',
      'retrofitParameters',
      'pvFactor',
      'batteryCapacity',
      'batteryScale',
      'batteryCycle',
      'batteryUse',
      'socMax',
      'socMin',
      'socLast',
      'powerContract',
      'batteryRate',
      'chargeEff',
      'dischargeEff',
      'status',
    ])
    expect(ADVANCED_SIMULATION_PARAMETERS.map((parameter) => parameter.key)).toEqual([
      'batteryRamp',
      'socInit',
      'weatherStation',
    ])
    expect(DEFAULT_SIMULATION_DRAFT.weatherStation).toBe('Eindhoven Airport')
  })

  it('renders the create scenario modal used by the dashboard flow', () => {
    render(<DashboardCreateScenarioModal open onClose={() => {}} />)

    expect(screen.getByRole('heading', { level: 2, name: 'New experiment' })).toBeInTheDocument()
    expect(screen.getByText('Retrofit package')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
  })

  it('hides advanced fields by default', () => {
    render(<DashboardCreateScenarioModal open onClose={() => {}} />)

    expect(screen.queryByText('Battery ramp (kW/step)')).not.toBeInTheDocument()
    expect(screen.queryByText('Initial SoC (%)')).not.toBeInTheDocument()
    expect(screen.queryByText('Weather station')).not.toBeInTheDocument()
  })

  it('shows advanced fields after opening the Advanced options disclosure', () => {
    render(<DashboardCreateScenarioModal open onClose={() => {}} />)

    fireEvent.click(screen.getByRole('button', { name: /advanced options/i }))

    expect(screen.getByText('Battery ramp (kW/step)')).toBeInTheDocument()
    expect(screen.getByText('Initial SoC (%)')).toBeInTheDocument()
    expect(screen.getByText('Weather station')).toBeInTheDocument()
  })

  it('collapses advanced fields on second Advanced click', () => {
    render(<DashboardCreateScenarioModal open onClose={() => {}} />)

    const toggle = screen.getByRole('button', { name: /advanced options/i })
    fireEvent.click(toggle)
    expect(screen.getByText('Battery ramp (kW/step)')).toBeInTheDocument()

    fireEvent.click(toggle)
    expect(screen.queryByText('Battery ramp (kW/step)')).not.toBeInTheDocument()
  })

  it('preserves advanced field values in the draft submitted to onCreate', () => {
    const onCreate = vi.fn()
    render(<DashboardCreateScenarioModal open onClose={() => {}} onCreate={onCreate} />)

    fireEvent.click(screen.getByRole('button', { name: /advanced options/i }))

    // Default batteryRamp is 0.30 — change it to 0.50
    const rampInputs = screen.getAllByDisplayValue('0.30')
    fireEvent.change(rampInputs[0], { target: { value: '0.50' } })

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    expect(onCreate).toHaveBeenCalledOnce()
    const draft = onCreate.mock.calls[0][0]
    expect(draft.batteryRamp).toBe('0.50')
    expect(draft.socInit).toBe('50.00')
    expect(draft.weatherStation).toBe('Eindhoven Airport')
  })

  it('submits the form on Enter and resets defaults back to initialDraft', () => {
    const onCreate = vi.fn()
    const initial = {
      ...DEFAULT_SIMULATION_DRAFT,
      description: 'Baseline campus run',
      retrofitPackage: 'basic',
    }
    render(
      <DashboardCreateScenarioModal
        open
        initialDraft={initial}
        onClose={() => {}}
        onCreate={onCreate}
      />,
    )

    const descInput = screen.getByLabelText('Description') as HTMLInputElement
    expect(descInput.value).toBe('Baseline campus run')

    fireEvent.change(descInput, { target: { value: 'Temporary edit' } })
    expect(descInput.value).toBe('Temporary edit')

    fireEvent.click(screen.getByRole('button', { name: /reset defaults/i }))
    expect(descInput.value).toBe('Baseline campus run')

    const form = descInput.closest('form')
    expect(form).not.toBeNull()
    fireEvent.submit(form!)

    expect(onCreate).toHaveBeenCalledOnce()
    expect(onCreate.mock.calls[0][0].description).toBe('Baseline campus run')
    // Lowercase "basic" normalized to canonical "Basic"
    expect(onCreate.mock.calls[0][0].retrofitPackage).toBe('Basic')
  })
})
