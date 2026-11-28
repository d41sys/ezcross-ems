import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { LiquidFx } from './liquid-fx'
import { Text } from './text'

const meta: Meta<typeof LiquidFx> = {
  title: 'Effects/LiquidFx',
  component: LiquidFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof LiquidFx>

export const Default: Story = {
  render: () => (
    <LiquidFx className="flex h-64 w-[32rem] items-center justify-center rounded-lg border border-(--border-subtle)">
      <div className="text-center">
        <Text as="span" variant="eyebrow">Thermal reservoir</Text>
        <Text as="h3" variant="heading" tone="default" className="mt-1">District hot water buffer</Text>
        <Text as="p" size="sm" tone="soft" className="mt-1">
          <Text as="span" mono>1,480 kWh</Text> stored
        </Text>
      </div>
    </LiquidFx>
  ),
}

export const Calm: Story = {
  render: () => (
    <LiquidFx speed={0.5} intensity={0.35} colors={['var(--accent-text)', 'var(--node-bess)']} className="h-48 w-[32rem] rounded-lg border border-(--border-subtle)" />
  ),
}
