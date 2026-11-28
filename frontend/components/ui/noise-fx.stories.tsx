import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { NoiseFx } from './noise-fx'
import { Text } from './text'

const meta: Meta<typeof NoiseFx> = {
  title: 'Effects/NoiseFx',
  component: NoiseFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof NoiseFx>

export const Card: Story = {
  render: () => (
    <NoiseFx className="rounded-lg">
      <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-6">
          <Text as="span" variant="eyebrow">Analog sensor signal</Text>
          <Text as="h4" size="lg" weight="semibold" tone="default" className="mt-1">Grid phase noise filter</Text>
          <Text as="p" size="sm" tone="soft" className="mt-1">Harmonic distortion compensation active.</Text>
        </div>
    </NoiseFx>
  ),
}

export const Colorized: Story = {
  render: () => (
    <NoiseFx colorize opacity={0.2} speed="fast" className="h-40 w-80 rounded-lg border border-(--border-subtle) bg-(--surface-subtle)" />
  ),
}
