import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { MatrixFx } from './matrix-fx'
import { Text } from './text'

const meta: Meta<typeof MatrixFx> = {
  title: 'Effects/MatrixFx',
  component: MatrixFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof MatrixFx>

export const DataRain: Story = {
  render: () => (
    <MatrixFx className="flex h-64 w-[28rem] items-center justify-center rounded-lg border border-(--border-subtle) bg-(--surface-bg)">
      <div className="rounded-md border border-(--border-subtle) bg-(--surface-bg) px-4 py-3 text-center">
        <Text as="span" variant="eyebrow" tone="brand">Telemetry feed</Text>
        <Text as="h4" size="base" weight="semibold" tone="default" className="mt-1">Smart meter pulse</Text>
        <Text as="p" mono variant="caption" className="mt-0.5">4,812 readings/min</Text>
      </div>
    </MatrixFx>
  ),
}

export const EnergyPalette: Story = {
  render: () => (
    <MatrixFx
      colors={['var(--node-pv)', 'var(--node-bess)', 'var(--accent-text)']}
      density={0.5}
      speed={1.4}
      className="h-48 w-[28rem] rounded-lg border border-(--border-subtle) bg-(--surface-bg)"
    />
  ),
}
