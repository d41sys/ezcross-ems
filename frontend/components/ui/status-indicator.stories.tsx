import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import * as React from 'react'
import { StatusIndicator, type StatusColor } from './status-indicator'
import { Text } from './text'

const ALL_COLORS: StatusColor[] = [
  'blue',
  'indigo',
  'violet',
  'magenta',
  'pink',
  'red',
  'orange',
  'yellow',
  'moss',
  'green',
  'emerald',
  'aqua',
  'cyan',
  'gray',
]

const meta: Meta<typeof StatusIndicator> = {
  title: 'Primitives/Display/StatusIndicator',
  component: StatusIndicator,
  tags: ['autodocs'],
  argTypes: {
    color: {
      control: 'select',
      options: ALL_COLORS,
    },
    size: {
      control: 'radio',
      options: ['s', 'm', 'l'],
    },
    interactive: {
      control: 'boolean',
    },
  },
}

export default meta
type Story = StoryObj<typeof StatusIndicator>

export const Default: Story = {
  args: {
    color: 'green',
    size: 'm',
    ariaLabel: 'Online status',
  },
}

export const AllColors: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Text as="span" variant="eyebrow">All Status Indicator Colors</Text>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 md:grid-cols-7">
        {ALL_COLORS.map((color) => (
          <div
            key={color}
            className="flex items-center gap-2 rounded-(--radius-sm) border border-(--border-subtle) bg-(--surface-default) p-2.5"
          >
            <StatusIndicator color={color} size="m" ariaLabel={`${color} status`} />
            <Text as="span" variant="small" weight="medium" className="capitalize text-(--text-soft)">{color}</Text>
          </div>
        ))}
      </div>
    </div>
  ),
}

export const Sizes: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Text as="span" variant="eyebrow">Size Scale</Text>
      <div className="flex items-center gap-6">
        <div className="flex items-center gap-2">
          <StatusIndicator color="green" size="s" ariaLabel="Small green status" />
          <Text as="span" variant="small" tone="soft">Small (s · 8px)</Text>
        </div>
        <div className="flex items-center gap-2">
          <StatusIndicator color="green" size="m" ariaLabel="Medium green status" />
          <Text as="span" variant="small" tone="soft">Medium (m · 10px)</Text>
        </div>
        <div className="flex items-center gap-2">
          <StatusIndicator color="green" size="l" ariaLabel="Large green status" />
          <Text as="span" variant="small" tone="soft">Large (l · 12px)</Text>
        </div>
      </div>
    </div>
  ),
}

export const WithLabels: Story = {
  render: () => (
    <div className="flex flex-col gap-4 p-4">
      <Text as="span" variant="eyebrow">Dot + Integrated Label</Text>
      <div className="flex flex-wrap gap-4">
        <StatusIndicator color="green" size="m" label="Asset Operational" />
        <StatusIndicator color="yellow" size="m" label="Peak Constraint Warning" />
        <StatusIndicator color="red" size="m" label="Curtailment Tripped" />
        <StatusIndicator color="blue" size="m" label="Telemetry Syncing" />
        <StatusIndicator color="gray" size="m" label="Standby Mode" />
      </div>
    </div>
  ),
}

export const Interactive: Story = {
  render: () => {
    function InteractiveDemo() {
      const [status, setStatus] = React.useState<'active' | 'paused'>('active')

      return (
        <div className="flex flex-col gap-3 p-4">
          <Text as="span" variant="eyebrow">Interactive Status with Focus & Press</Text>
          <div>
            <StatusIndicator
              interactive
              color={status === 'active' ? 'green' : 'gray'}
              size="m"
              label={`Dispatch Schedule: ${status.toUpperCase()} (click to toggle)`}
              onClick={() => setStatus((s) => (s === 'active' ? 'paused' : 'active'))}
            />
          </div>
        </div>
      )
    }

    return <InteractiveDemo />
  },
}

export const InAssetRows: Story = {
  render: () => {
    const assets = [
      { name: 'Rooftop Solar Array 120 kWp', status: 'Exporting 98 kW', color: 'green' as StatusColor },
      { name: 'Tesla Megapack 2 MWh BESS', status: 'Charging (DA price negative)', color: 'blue' as StatusColor },
      { name: 'District Heat Pump Primary', status: 'High Temperature Warning', color: 'yellow' as StatusColor },
      { name: 'Substation Intertie 10 kV', status: 'Overload Protection Tripped', color: 'red' as StatusColor },
      { name: 'Backup Diesel Genset', status: 'Standby / Offline', color: 'gray' as StatusColor },
    ]

    return (
      <div className="flex flex-col gap-2 p-4">
        <Text as="span" variant="eyebrow">DigiRES Asset Telemetry List</Text>
        <div className="divide-y divide-(--border-subtle) rounded-(--radius-lg) border border-(--border-subtle) bg-(--surface-default)">
          {assets.map((asset) => (
            <div key={asset.name} className="flex items-center justify-between p-3">
              <div className="flex items-center gap-3">
                <StatusIndicator color={asset.color} size="s" ariaLabel={asset.status} />
                <Text as="span" className="text-sm font-medium text-(--text-default)">{asset.name}</Text>
              </div>
              <Text as="span" mono size="xs" tone="soft">{asset.status}</Text>
            </div>
          ))}
        </div>
      </div>
    )
  },
}
