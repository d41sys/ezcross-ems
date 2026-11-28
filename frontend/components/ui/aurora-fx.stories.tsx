import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { AuroraFx } from './aurora-fx'
import { Text } from './text'

const meta: Meta<typeof AuroraFx> = {
  title: 'Effects/AuroraFx',
  component: AuroraFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof AuroraFx>

export const GreenEnergyAurora: Story = {
  render: () => (
    <div className="relative h-64 w-full max-w-lg overflow-hidden rounded-lg border border-(--border-subtle)">
      <AuroraFx
        colors={['#0B6E3B', '#22c55e', '#06b6d4', '#10b981']}
        speed={1}
        intensity={1.2}
        className="h-full w-full flex items-center justify-center p-6"
      >
        <div className="text-center">
          <Text as="span" variant="eyebrow">Grid Status</Text>
          <Text as="h3" variant="heading" className="mt-1">
            100% Renewable Dispatch
          </Text>
          <Text as="p" variant="small" className="mt-0.5">
            District microgrid self-consumption active
          </Text>
        </div>
      </AuroraFx>
    </div>
  ),
}

export const HighIntensity: Story = {
  render: () => (
    <div className="relative h-64 w-full max-w-lg overflow-hidden rounded-lg border border-(--border-subtle)">
      <AuroraFx
        speed={1.5}
        intensity={2}
        className="h-full w-full flex items-center justify-center p-6"
      >
        <div className="text-center">
          <Text as="h4" variant="subheading" weight="bold">High Energy Surge</Text>
        </div>
      </AuroraFx>
    </div>
  ),
}
