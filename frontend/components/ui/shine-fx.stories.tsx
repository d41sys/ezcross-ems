import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { ShineFx } from './shine-fx'
import { Text } from './text'

const meta: Meta<typeof ShineFx> = {
  title: 'Effects/ShineFx',
  component: ShineFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof ShineFx>

export const CardSweep: Story = {
  render: () => (
    <ShineFx className="rounded-lg">
      <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-6">
          <Text as="span" variant="eyebrow">High-yield asset</Text>
          <Text as="h4" size="lg" weight="semibold" tone="default" className="mt-1">Battery peak shaving</Text>
          <Text as="p" size="sm" tone="soft" className="mt-1">Arbitrage across day-ahead and intraday sessions.</Text>
        </div>
    </ShineFx>
  ),
}

export const Inverse: Story = {
  render: () => (
    <ShineFx inverse intensity={0.2} speed={2.4} className="rounded-md">
      <Text as="span" mono size="sm" tone="default" className="inline-block rounded-md bg-(--surface-subtle) px-3 py-1.5">€ 3,180 saved · July</Text>
    </ShineFx>
  ),
}
