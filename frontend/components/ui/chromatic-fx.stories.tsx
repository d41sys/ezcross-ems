import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { ChromaticFx } from './chromatic-fx'
import { Text } from './text'

const meta: Meta<typeof ChromaticFx> = {
  title: 'Effects/ChromaticFx',
  component: ChromaticFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof ChromaticFx>

export const OnHover: Story = {
  render: () => (
    <ChromaticFx aberration={3}>
      <Text as="p" mono size="3xl" weight="semibold" tone="default" className="cursor-default select-none">420.5 kW PEAK</Text>
    </ChromaticFx>
  ),
}

export const Continuous: Story = {
  render: () => (
    <ChromaticFx aberration={3} animate speed="fast">
      <div className="rounded-lg border border-(--border-subtle) bg-(--surface-bg) px-6 py-4 text-center">
        <Text as="span" variant="eyebrow">Grid surge alert</Text>
        <Text as="p" mono size="xl" weight="semibold" tone="default" className="mt-1">+0.48 Hz deviation</Text>
      </div>
    </ChromaticFx>
  ),
}

export const Vertical: Story = {
  render: () => (
    <ChromaticFx aberration={2} animate vertical speed="slow">
      <Text as="p" size="2xl" weight="semibold" tone="default">Frequency containment</Text>
    </ChromaticFx>
  ),
}
