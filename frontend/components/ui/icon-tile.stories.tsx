import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { BatteryCharging, Sun, Zap } from '@/components/ui/solar-icons'
import { IconTile } from './icon-tile'
import { Text } from './text'

const meta = {
  title: 'Primitives/Display/IconTile',
  component: IconTile,
  args: { children: <Sun className="size-4" /> },
} satisfies Meta<typeof IconTile>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}
export const VariantsAndSizes: Story = {
  render: () => (
    <div className="flex flex-col gap-4">
      {(['default', 'subtle', 'brand'] as const).map(variant => (
        <div key={variant} className="flex items-center gap-3">
          <Text as="span" className="w-16 text-eyebrow text-(--text-muted)">{variant}</Text>
          <IconTile variant={variant} size="sm"><Zap className="size-3.5" /></IconTile>
          <IconTile variant={variant} size="md"><BatteryCharging className="size-4" /></IconTile>
          <IconTile variant={variant} size="lg"><Sun className="size-5" /></IconTile>
        </div>
      ))}
    </div>
  ),
}
