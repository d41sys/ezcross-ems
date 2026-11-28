import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { ObsidianFx } from './obsidian-fx'
import { Text } from './text'

const meta: Meta<typeof ObsidianFx> = {
  title: 'Effects/ObsidianFx',
  component: ObsidianFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof ObsidianFx>

export const Specular: Story = {
  render: () => (
    <ObsidianFx className="w-80 rounded-lg p-6">
      <Text as="span" variant="eyebrow" className="text-(--graphite-400)">Microgrid hub</Text>
      <Text as="h4" size="lg" weight="semibold" className="mt-1">Gent Dampoort</Text>
      <Text as="p" size="sm" className="mt-1 text-(--graphite-300)">
        Peak <Text as="span" mono>512 kW</Text> · self-consumption <Text as="span" mono>71%</Text>
      </Text>
    </ObsidianFx>
  ),
}

export const WarmLight: Story = {
  render: () => (
    <ObsidianFx lightColor="var(--node-pv)" intensity={0.7} className="w-80 rounded-lg p-6">
      <Text as="span" variant="eyebrow" className="text-(--graphite-400)">PV array</Text>
      <Text as="h4" size="lg" weight="semibold" className="mt-1">450 kWp rooftop</Text>
    </ObsidianFx>
  ),
}
