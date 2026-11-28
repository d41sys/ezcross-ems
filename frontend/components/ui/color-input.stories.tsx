import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { ColorInput, ColorSwatch, ENERGY_COLOR_SWATCHES } from './color-input'
import { Text } from './text'

const meta: Meta<typeof ColorInput> = {
  title: 'Components/ColorInput',
  component: ColorInput,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof ColorInput>

export const InlinePanel: Story = {
  render: () => {
    const [color, setColor] = useState('#22c55e')
    return (
      <div className="w-80 p-4">
        <Text variant="eyebrow" className="block mb-2">Solar PV Node Color</Text>
        <ColorInput
          value={color}
          onChange={(e) => setColor(e.target.value)}
        />
      </div>
    )
  },
}

export const PopoverDropdown: Story = {
  render: () => {
    const [color, setColor] = useState('#3b82f6')
    return (
      <div className="w-80 p-4">
        <Text variant="eyebrow" className="block mb-2">BESS Storage Node Color</Text>
        <ColorInput
          popover
          value={color}
          onChange={(e) => setColor(e.target.value)}
        />
      </div>
    )
  },
}

export const StandaloneColorSwatches: Story = {
  render: () => {
    const [selected, setSelected] = useState('#22c55e')
    return (
      <div className="flex flex-col gap-3 p-4">
        <Text variant="eyebrow">Energy Asset Swatches</Text>
        <div className="flex items-center gap-2">
          {ENERGY_COLOR_SWATCHES.slice(0, 6).map((item) => (
            <ColorSwatch
              key={item.hex}
              color={item.hex}
              isSelected={selected === item.hex}
              onClick={() => setSelected(item.hex)}
              title={item.label}
              aria-label={item.label}
            />
          ))}
        </div>
      </div>
    )
  },
}
