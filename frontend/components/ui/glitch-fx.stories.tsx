import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { GlitchFx } from './glitch-fx'
import { Text } from './text'

const meta: Meta<typeof GlitchFx> = {
  title: 'Effects/GlitchFx',
  component: GlitchFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof GlitchFx>

export const Bursts: Story = {
  render: () => (
    <GlitchFx speed="fast" interval={2400}>
      <div className="rounded-lg border border-(--danger-border) bg-(--danger-surface) px-6 py-4 text-center">
        <Text as="span" variant="eyebrow" tone="danger">Transformer overload</Text>
        <Text as="p" mono size="lg" weight="semibold" tone="danger" className="mt-1">98.4% capacity</Text>
      </div>
    </GlitchFx>
  ),
}

export const OnHover: Story = {
  render: () => (
    <GlitchFx trigger="hover">
      <Text as="p" mono size="2xl" weight="semibold" tone="default">SUBSTATION NORD-1</Text>
    </GlitchFx>
  ),
}
