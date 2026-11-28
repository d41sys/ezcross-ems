import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { TiltFx } from './tilt-fx'
import { Text } from './text'

const meta: Meta<typeof TiltFx> = {
  title: 'Effects/TiltFx',
  component: TiltFx,
  parameters: { layout: 'centered' },
}

export default meta
type Story = StoryObj<typeof TiltFx>

export const Card: Story = {
  render: () => (
    <TiltFx className="rounded-lg">
      <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-6">
        <Text as="span" variant="eyebrow">BESS module</Text>
        <Text as="h4" size="lg" weight="semibold" tone="default" className="mt-1">Uppsala Solby battery</Text>
        <div className="mt-4 flex justify-between border-t border-(--border-subtle) pt-3 text-sm">
          <Text as="span" tone="muted">Capacity</Text>
          <Text as="span" mono tone="default">1,000 kWh</Text>
        </div>
      </div>
    </TiltFx>
  ),
}

export const Strong: Story = {
  render: () => (
    <TiltFx maxTilt={14} glare={false} className="rounded-lg">
      <div className="w-80 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-6">
          <Text as="span" variant="eyebrow">Interactive</Text>
          <Text as="h4" size="lg" weight="semibold" tone="default" className="mt-1">Move the pointer</Text>
          <Text as="p" size="sm" tone="soft" className="mt-1">Stronger tilt without glare.</Text>
        </div>
    </TiltFx>
  ),
}
