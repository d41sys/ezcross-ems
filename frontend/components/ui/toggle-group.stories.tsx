import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { Battery, LayoutGrid, List, Network, Sun } from '@/components/ui/solar-icons'
import { ToggleGroup, ToggleGroupItem } from './toggle-group'
import { Text } from './text'

const meta: Meta<typeof ToggleGroup> = {
  title: 'Primitives/Actions/ToggleGroup',
  component: ToggleGroup,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof ToggleGroup>

export const Default: Story = {
  render: () => {
    const [resolution, setResolution] = useState('hourly')
    return (
      <ToggleGroup type="single" value={resolution} onValueChange={setResolution} aria-label="Simulation resolution">
        <ToggleGroupItem value="15min">15 min</ToggleGroupItem>
        <ToggleGroupItem value="hourly">Hourly</ToggleGroupItem>
        <ToggleGroupItem value="daily">Daily</ToggleGroupItem>
      </ToggleGroup>
    )
  },
}

export const WithIcons: Story = {
  render: () => {
    const [asset, setAsset] = useState('pv')
    return (
      <ToggleGroup type="single" value={asset} onValueChange={setAsset} aria-label="Asset view">
        <ToggleGroupItem value="pv"><Sun />PV 145 kWp</ToggleGroupItem>
        <ToggleGroupItem value="bess"><Battery />BESS 500 kWh</ToggleGroupItem>
        <ToggleGroupItem value="grid"><Network />Grid NL</ToggleGroupItem>
      </ToggleGroup>
    )
  },
}

export const Sizes: Story = {
  render: () => {
    const [market, setMarket] = useState('nl')
    return (
      <div className="flex flex-col items-start gap-4">
        {(['sm', 'md'] as const).map((size) => (
          <div key={size} className="flex flex-col gap-1.5">
            <Text variant="eyebrow">{size}</Text>
            <ToggleGroup type="single" size={size} value={market} onValueChange={setMarket} aria-label={`Market ${size}`}>
              <ToggleGroupItem value="nl">NL</ToggleGroupItem>
              <ToggleGroupItem value="se">SE3</ToggleGroupItem>
              <ToggleGroupItem value="be">BE</ToggleGroupItem>
            </ToggleGroup>
          </div>
        ))}
      </div>
    )
  },
}

export const IconOnlyViewSwitch: Story = {
  name: 'Icon-only (view switch)',
  render: () => {
    const [view, setView] = useState('table')
    return (
      <ToggleGroup type="single" size="sm" value={view} onValueChange={setView} aria-label="View">
        <ToggleGroupItem value="table" aria-label="Table view"><List /></ToggleGroupItem>
        <ToggleGroupItem value="grid" aria-label="Grid view"><LayoutGrid /></ToggleGroupItem>
      </ToggleGroup>
    )
  },
}

export const Multiple: Story = {
  name: 'Multiple (chart layers)',
  render: () => {
    const [layers, setLayers] = useState(['pv', 'load'])
    return (
      <ToggleGroup type="multiple" value={layers} onValueChange={setLayers} aria-label="Chart layers">
        <ToggleGroupItem value="pv">PV</ToggleGroupItem>
        <ToggleGroupItem value="load">Load</ToggleGroupItem>
        <ToggleGroupItem value="soc">BESS SoC</ToggleGroupItem>
        <ToggleGroupItem value="price">€/MWh</ToggleGroupItem>
      </ToggleGroup>
    )
  },
}

export const Disabled: Story = {
  render: () => (
    <ToggleGroup type="single" defaultValue="be" aria-label="Country">
      <ToggleGroupItem value="nl">NL</ToggleGroupItem>
      <ToggleGroupItem value="se" disabled>SE</ToggleGroupItem>
      <ToggleGroupItem value="be">BE</ToggleGroupItem>
    </ToggleGroup>
  ),
}
