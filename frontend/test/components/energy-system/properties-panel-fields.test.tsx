import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { PropertiesPanel } from '@/components/energy-system/properties-panel'
import type { NodeState } from '@/components/energy-system/types'

// ── Shared factory ───────────────────────────────────────────────────────────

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

// ── bessNode ─────────────────────────────────────────────────────────────────

describe('PropertiesPanel — bessNode', () => {
  it('renders the BESS-specific field labels', () => {
    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="Battery Storage"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    // Expand the panel to reveal all fields beyond the 5-row collapsed limit
    const moreBtn = screen.queryByRole('button', { name: /more/i })
    if (moreBtn) fireEvent.click(moreBtn)

    expect(screen.getByText(/Battery Capacity/i)).toBeInTheDocument()
    expect(screen.getByText(/SoC Max/i)).toBeInTheDocument()
    expect(screen.getByText(/SoC Min/i)).toBeInTheDocument()
    expect(screen.getByText(/Initial SoC/i)).toBeInTheDocument()
  })

  it('calls onChange with updated storage_kwh when Battery Capacity input changes', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="Battery Storage"
        state={makeState({ storage_kwh: 100 })}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    // Find the input next to the "Battery Capacity (kWh)" label.
    const label = screen.getByText(/Battery Capacity/i)
    // The input is a sibling in the same flex row.
    const row = label.closest('div')!
    const input = row.parentElement!.querySelector('input[type="number"]') as HTMLInputElement

    fireEvent.change(input, { target: { value: '500' } })

    expect(onChange).toHaveBeenCalledWith('bess', { storage_kwh: 500 })
  })

  it('does not call onChange for NaN input', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="BESS"
        state={makeState()}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    const inputs = screen.getAllByRole('spinbutton')
    fireEvent.change(inputs[0], { target: { value: 'abc' } })

    expect(onChange).not.toHaveBeenCalled()
  })
})

// ── boilerNode ────────────────────────────────────────────────────────────────

describe('PropertiesPanel — boilerNode', () => {
  it('renders Rated Output and Efficiency fields', () => {
    render(
      <PropertiesPanel
        nodeId="boiler"
        nodeKind="boilerNode"
        nodeLabel="Gas Boiler"
        state={makeState({ capacity_kw: 80, efficiency: 90 })}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    expect(screen.getByText(/Rated Output/i)).toBeInTheDocument()
    expect(screen.getByText(/Efficiency/i)).toBeInTheDocument()
  })

  it('calls onChange with the new capacity_kw value', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="boiler"
        nodeKind="boilerNode"
        nodeLabel="Gas Boiler"
        state={makeState({ capacity_kw: 80 })}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    const inputs = screen.getAllByRole('spinbutton')
    fireEvent.change(inputs[0], { target: { value: '150' } })

    expect(onChange).toHaveBeenCalledWith('boiler', { capacity_kw: 150 })
  })
})

// ── heatPumpNode ──────────────────────────────────────────────────────────────

describe('PropertiesPanel — heatPumpNode', () => {
  it('renders Thermal Output and COP fields', () => {
    render(
      <PropertiesPanel
        nodeId="hp"
        nodeKind="heatPumpNode"
        nodeLabel="Heat Pump"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    expect(screen.getByText(/Thermal Output/i)).toBeInTheDocument()
    expect(screen.getByText(/COP/i)).toBeInTheDocument()
  })

  it('renders a hint about Coefficient of Performance', () => {
    render(
      <PropertiesPanel
        nodeId="hp"
        nodeKind="heatPumpNode"
        nodeLabel="Heat Pump"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    expect(screen.getByText(/Coefficient of Performance/i)).toBeInTheDocument()
  })
})

// ── electricityDemandNode ─────────────────────────────────────────────────────

describe('PropertiesPanel — electricityDemandNode', () => {
  it('renders the Capacity Contract field', () => {
    render(
      <PropertiesPanel
        nodeId="elec-demand"
        nodeKind="electricityDemandNode"
        nodeLabel="Electricity Demand"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    expect(screen.getByText(/Capacity Contract/i)).toBeInTheDocument()
  })

  it('renders the demand file upload section', () => {
    render(
      <PropertiesPanel
        nodeId="elec-demand"
        nodeKind="electricityDemandNode"
        nodeLabel="Electricity Demand"
        state={makeState({ demand_profile_file_name: 'load.csv' })}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    // The upload button text includes the persisted filename.
    expect(screen.getByRole('button', { name: /load\.csv/i })).toBeInTheDocument()
  })
})

// ── gridNode ──────────────────────────────────────────────────────────────────

describe('PropertiesPanel — gridNode', () => {
  it('renders the node label as the component title', () => {
    render(
      <PropertiesPanel
        nodeId="grid"
        nodeKind="gridNode"
        nodeLabel="Electricity Grid"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    expect(screen.getByText('Electricity Grid')).toBeInTheDocument()
  })

  it('does not show numeric input fields (grid has no FIELDS config)', () => {
    render(
      <PropertiesPanel
        nodeId="grid"
        nodeKind="gridNode"
        nodeLabel="Electricity Grid"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    // gridNode has no FIELDS entries, so no number spinbuttons should exist.
    expect(screen.queryAllByRole('spinbutton')).toHaveLength(0)
  })
})

// ── Close button ──────────────────────────────────────────────────────────────

describe('PropertiesPanel — close button', () => {
  it('calls onClose when the × button is clicked', () => {
    const onClose = vi.fn()

    render(
      <PropertiesPanel
        nodeId="grid"
        nodeKind="gridNode"
        nodeLabel="Grid"
        state={makeState()}
        onClose={onClose}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /close properties/i }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})

// ── Rename functionality ──────────────────────────────────────────────────────

describe('PropertiesPanel — rename', () => {
  it('enters rename mode and shows a text input when the edit button is clicked', () => {
    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="My Battery"
        state={makeState()}
        onClose={() => {}}
        onChange={() => {}}
        onToggle={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /edit component name/i }))
    expect(screen.getByRole('textbox', { name: /rename component/i })).toBeInTheDocument()
  })

  it('calls onChange with the new label when Enter is pressed in rename mode', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="Old Name"
        state={makeState()}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /edit component name/i }))
    const input = screen.getByRole('textbox', { name: /rename component/i })

    fireEvent.change(input, { target: { value: 'New Name' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(onChange).toHaveBeenCalledWith('bess', { label: 'New Name' })
  })

  it('discards the rename and restores the original label when Escape is pressed', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="Original"
        state={makeState()}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /edit component name/i }))
    const input = screen.getByRole('textbox', { name: /rename component/i })

    fireEvent.change(input, { target: { value: 'Discard Me' } })
    fireEvent.keyDown(input, { key: 'Escape' })

    // onChange should NOT be called.
    expect(onChange).not.toHaveBeenCalled()
    // Original label still displayed.
    expect(screen.getByText('Original')).toBeInTheDocument()
  })

  it('calls onChange with new label when save button is clicked', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="Old"
        state={makeState()}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /edit component name/i }))
    const input = screen.getByRole('textbox', { name: /rename component/i })
    fireEvent.change(input, { target: { value: 'Updated' } })

    fireEvent.click(screen.getByRole('button', { name: /save component name/i }))
    expect(onChange).toHaveBeenCalledWith('bess', { label: 'Updated' })
  })

  it('does not call onChange when an empty label is saved', () => {
    const onChange = vi.fn()

    render(
      <PropertiesPanel
        nodeId="bess"
        nodeKind="bessNode"
        nodeLabel="Non-empty"
        state={makeState()}
        onClose={() => {}}
        onChange={onChange}
        onToggle={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /edit component name/i }))
    const input = screen.getByRole('textbox', { name: /rename component/i })
    fireEvent.change(input, { target: { value: '   ' } }) // whitespace only
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(onChange).not.toHaveBeenCalled()
  })
})
