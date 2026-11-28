import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { Switch } from './switch'

const meta: Meta<typeof Switch> = {
  title: 'Primitives/Inputs/Switch',
  component: Switch,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof Switch>

export const Default: Story = {
  args: {
    ariaLabel: 'Toggle battery auto-dispatch',
  },
}

export const WithLabel: Story = {
  render: () => {
    const [enabled, setEnabled] = useState(true)
    return (
      <Switch
        checked={enabled}
        onCheckedChange={setEnabled}
        label="Enable autonomous battery peak shaving (Cap: 250 kW)"
      />
    )
  },
}

export const Loading: Story = {
  args: {
    loading: true,
    checked: true,
    label: 'Synchronizing inverter telemetry with grid operator…',
  },
}

export const Reverse: Story = {
  render: () => (
    <div className="w-96 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-4">
      <Switch
        reverse
        defaultChecked
        label="Prioritize solar PV self-consumption"
      />
    </div>
  ),
}

export const Disabled: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Switch disabled label="Direct Spot Market Participation (Locked)" />
      <Switch disabled defaultChecked label="Feeder Thermal Overload Protection (Always On)" />
    </div>
  ),
}
