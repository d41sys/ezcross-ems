import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from './select'

const meta: Meta<typeof Select> = {
  title: 'Primitives/Inputs/Select',
  component: Select,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Select>

export const Default: Story = {
  render: () => (
    <div className="w-72">
      <Select defaultValue="pv-rooftop">
        <SelectTrigger aria-label="Select energy asset">
          <SelectValue placeholder="Select primary asset…" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="pv-rooftop">Rooftop Solar PV (150 kWp)</SelectItem>
          <SelectItem value="bess-storage">Battery Storage (250 kWh)</SelectItem>
          <SelectItem value="heat-pump">Air-Water Heat Pump (45 kW)</SelectItem>
          <SelectItem value="grid-connection">Utility Grid Interconnection</SelectItem>
        </SelectContent>
      </Select>
    </div>
  ),
}

export const OpenState: Story = {
  render: () => (
    <div className="w-72 pb-56">
      <Select defaultValue="pv-rooftop" defaultOpen>
        <SelectTrigger aria-label="Select energy asset">
          <SelectValue placeholder="Select primary asset…" />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            <SelectLabel>Generation Assets</SelectLabel>
            <SelectItem value="pv-rooftop">Rooftop Solar PV (150 kWp)</SelectItem>
            <SelectItem value="pv-ground">Ground-mounted Solar (500 kWp)</SelectItem>
            <SelectItem value="wind-turbine">Small Wind Turbine (20 kW)</SelectItem>
          </SelectGroup>
          <SelectSeparator />
          <SelectGroup>
            <SelectLabel>Storage & Flex</SelectLabel>
            <SelectItem value="bess-storage">Lithium-ion BESS (250 kWh)</SelectItem>
            <SelectItem value="thermal-storage">Thermal Buffer Tank (1000 L)</SelectItem>
            <SelectItem value="ev-chargers" disabled>Smart EV Fleet Chargers (Offline)</SelectItem>
          </SelectGroup>
        </SelectContent>
      </Select>
    </div>
  ),
}

export const MarketZones: Story = {
  render: () => (
    <div className="w-72">
      <Select defaultValue="nl-dam">
        <SelectTrigger aria-label="Select market zone">
          <SelectValue placeholder="Choose tariff zone…" />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            <SelectLabel>Day-Ahead Spot Markets</SelectLabel>
            <SelectItem value="nl-dam">Netherlands (EPEX Spot NL - €/MWh)</SelectItem>
            <SelectItem value="be-dam">Belgium (EPEX Spot BE - €/MWh)</SelectItem>
            <SelectItem value="se3-dam">Sweden SE3 (Nord Pool - SEK/MWh)</SelectItem>
          </SelectGroup>
          <SelectSeparator />
          <SelectGroup>
            <SelectLabel>Ancillary Services</SelectLabel>
            <SelectItem value="fcr-d">FCR-D Frequency Containment</SelectItem>
            <SelectItem value="afrr">aFRR Secondary Balancing Reserve</SelectItem>
          </SelectGroup>
        </SelectContent>
      </Select>
    </div>
  ),
}

export const Disabled: Story = {
  render: () => (
    <div className="w-72">
      <Select disabled defaultValue="locked-grid">
        <SelectTrigger aria-label="Locked grid profile">
          <SelectValue placeholder="Select market profile…" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="locked-grid">Grid Feeder A (Locked by DNO)</SelectItem>
        </SelectContent>
      </Select>
    </div>
  ),
}
