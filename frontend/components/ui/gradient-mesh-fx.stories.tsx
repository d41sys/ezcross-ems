import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { GradientMeshFx } from './gradient-mesh-fx'
import { Text } from './text'

const meta: Meta<typeof GradientMeshFx> = {
  title: 'Effects/GradientMeshFx',
  component: GradientMeshFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof GradientMeshFx>

export const RenewableEnergyMesh: Story = {
  render: () => (
    <div className="relative h-64 w-full max-w-lg overflow-hidden rounded-lg border border-(--border-subtle)">
      <GradientMeshFx
        colors={['#0B6E3B', '#22c55e', '#06b6d4', '#10b981', '#16a34a']}
        speed={1}
        blur={70}
        className="h-full w-full flex items-center justify-center p-6"
      >
        <div className="text-center">
          <Text as="span" variant="eyebrow">Eco Dispatch</Text>
          <Text as="h3" variant="heading" weight="bold" className="mt-1">
            Zero Carbon Operation
          </Text>
          <Text as="p" variant="small" className="mt-1">
            Active solar and wind priority dispatching
          </Text>
        </div>
      </GradientMeshFx>
    </div>
  ),
}

export const SolarPeakMesh: Story = {
  render: () => (
    <div className="relative h-64 w-full max-w-lg overflow-hidden rounded-lg border border-(--border-subtle)">
      <GradientMeshFx
        colors={['#f59e0b', '#f97316', '#eab308', '#22c55e', '#0B6E3B']}
        speed={1.2}
        blur={80}
        className="h-full w-full flex items-center justify-center p-6"
      >
        <div className="text-center">
          <Text as="h4" variant="subheading" weight="bold">Midday Solar Influx</Text>
        </div>
      </GradientMeshFx>
    </div>
  ),
}
