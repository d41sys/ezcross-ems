import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { ParticlesFx } from './particles-fx'
import { Text } from './text'

const meta: Meta<typeof ParticlesFx> = {
  title: 'Effects/ParticlesFx',
  component: ParticlesFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof ParticlesFx>

export const EnergyGridNetwork: Story = {
  render: () => (
    <div className="relative h-72 w-full max-w-lg rounded-lg overflow-hidden border border-(--border-subtle) bg-(--surface-canvas)">
      <ParticlesFx
        count={50}
        color="#0B6E3B"
        connections
        mouseRepel
        speed={0.8}
        className="h-full w-full flex items-center justify-center p-6"
      >
        <div className="text-center p-4 rounded-lg bg-(--surface-bg)/80 border border-(--border-subtle)">
          <Text as="span" variant="eyebrow">Distributed Topology</Text>
          <Text as="h4" size="lg" weight="bold" tone="default" className="mt-1">Grid Node Mesh</Text>
          <Text as="p" variant="small" className="mt-0.5">Move mouse to repel active nodes</Text>
        </div>
      </ParticlesFx>
    </div>
  ),
}
