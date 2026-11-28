import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import * as React from 'react'
import { Legend, type LegendItem } from './legend'
import { Text } from './text'

const sampleItems: LegendItem[] = [
  { label: 'Solar PV', color: 'var(--status-yellow)', shape: 'dot', value: '42.5 kW' },
  { label: 'Grid Import', color: 'var(--status-blue)', shape: 'square', value: '18.2 kW' },
  { label: 'Battery Storage', color: 'var(--interactive-primary-bg)', shape: 'line', value: '95% SOC' },
  { label: 'Heat Demand', color: 'var(--status-orange)', shape: 'dashed', value: '31.0 kW' },
]

const meta: Meta<typeof Legend> = {
  title: 'Primitives/Display/Legend',
  component: Legend,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Legend>

export const Default: Story = {
  args: {
    items: sampleItems,
    orientation: 'horizontal',
  },
}

export const Vertical: Story = {
  args: {
    items: sampleItems,
    orientation: 'vertical',
  },
}

export const Shapes: Story = {
  render: () => (
    <div className="flex flex-col gap-6 p-6 max-w-xl">
      <div>
        <Text variant="eyebrow" size="xs" tone="muted" className="mb-2 block">
          Shape variants
        </Text>
        <Legend
          items={[
            { label: 'Dot indicator', color: 'var(--status-blue)', shape: 'dot', value: '120 kW' },
            { label: 'Square indicator', color: 'var(--status-green)', shape: 'square', value: '85 kW' },
            { label: 'Line indicator', color: 'var(--status-violet)', shape: 'line', value: '45 kW' },
            { label: 'Dashed line indicator', color: 'var(--status-orange)', shape: 'dashed', value: '30 kW' },
          ]}
        />
      </div>
    </div>
  ),
}

export const InteractiveHover: Story = {
  render: function InteractiveExample() {
    const [hoveredIndex, setHoveredIndex] = React.useState<number | null>(null)

    return (
      <div className="flex flex-col gap-4 p-6 max-w-xl">
        <Text variant="eyebrow" size="xs" tone="muted">
          Active series:{' '}
          <Text as="span" variant="numeric" tone="default">
            {hoveredIndex !== null ? sampleItems[hoveredIndex]?.label : 'All visible'}
          </Text>
        </Text>
        <Legend
          items={sampleItems}
          onItemHover={setHoveredIndex}
          className="p-3 rounded-lg border border-(--border-default) bg-(--surface-subtle)"
        />
      </div>
    )
  },
}
