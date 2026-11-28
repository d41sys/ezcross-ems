import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { Slider } from './slider'

const meta: Meta<typeof Slider> = {
  title: 'Primitives/Inputs/Slider',
  component: Slider,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Slider>

export const Default: Story = {
  render: () => {
    const [val, setVal] = useState(40)
    return (
      <div className="w-80 p-4">
        <Slider value={val} onChange={setVal} label="Grid feed-in curtailment limit (%)" showValue />
      </div>
    )
  },
}

export const BatteryStorageSOC: Story = {
  render: () => {
    const [soc, setSoc] = useState(72)
    return (
      <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-5">
        <Slider
          value={soc}
          onChange={setSoc}
          label="BESS Target State of Charge (kWh / %)"
          showValue
          min={10}
          max={95}
          step={1}
        />
      </div>
    )
  },
}

export const HeatPumpCapacity: Story = {
  render: () => {
    const [power, setPower] = useState(32.5)
    return (
      <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-5">
        <Slider
          value={power}
          onChange={setPower}
          label="Heat Pump Thermal Output (kW)"
          showValue
          min={5}
          max={60}
          step={0.5}
        />
      </div>
    )
  },
}

export const Disabled: Story = {
  render: () => (
    <div className="w-80 p-4">
      <Slider value={80} disabled label="Utility Export Cap (Fixed 250 kW)" showValue />
    </div>
  ),
}
