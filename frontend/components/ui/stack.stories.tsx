import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Badge } from './badge'
import { Button } from './button'
import { Stack } from './stack'
import { Text } from './text'

const meta: Meta<typeof Stack> = {
  title: 'Foundations/Layout',
  component: Stack,
  tags: ['autodocs'],
  argTypes: {
    direction: { control: 'inline-radio', options: ['column', 'row'] },
    gap: { control: 'select', options: [0, 0.5, 1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 12, 16] },
    align: { control: 'select', options: [undefined, 'start', 'center', 'end', 'stretch', 'baseline'] },
    justify: { control: 'select', options: [undefined, 'start', 'center', 'end', 'between', 'around', 'evenly'] },
    wrap: { control: 'boolean' },
  },
}

export default meta
type Story = StoryObj<typeof Stack>

const tile = 'rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3'

export const Column: Story = {
  args: { direction: 'column', gap: 3 },
  render: (args) => (
    <Stack {...args} className="max-w-md">
      {['Load profile ingestion', 'Asset sizing', 'Dispatch optimisation'].map((step, index) => (
        <div key={step} className={tile}>
          <Text variant="eyebrow">
            Stage <Text as="span" mono>{index + 1}</Text>
          </Text>
          <Text weight="medium">{step}</Text>
        </div>
      ))}
    </Stack>
  ),
}

export const Row: Story = {
  args: { direction: 'row', gap: 4, align: 'center', justify: 'between' },
  render: (args) => (
    <Stack {...args} className={`max-w-xl ${tile}`}>
      <Stack gap={0.5}>
        <Text variant="eyebrow">Battery asset</Text>
        <Text weight="semibold">BESS-Sub-100</Text>
      </Stack>
      <Stack direction="row" gap={2} align="center">
        <Badge variant="success" dot>
          Online
        </Badge>
        <Button size="sm" variant="outline">
          Details
        </Button>
      </Stack>
    </Stack>
  ),
}

export const Wrap: Story = {
  args: { direction: 'row', gap: 2, wrap: true },
  render: (args) => (
    <Stack {...args} className="max-w-sm">
      {['PV 250 kWp', 'BESS 500 kWh', 'Heat pump 400 kW', 'EV depot', 'Biogas CHP', 'Flywheel UPS'].map((asset) => (
        <Badge key={asset} variant="neutral">
          {asset}
        </Badge>
      ))}
    </Stack>
  ),
}

export const Grid: Story = {
  args: { columns: 3, gap: 4 },
  render: (args) => (
    <Stack {...args} className="max-w-3xl">
      {[
        ['BESS state of charge', '78.4', '%'],
        ['Solar PV output', '184', 'kW'],
        ['District thermal load', '312', 'kWth'],
      ].map(([label, value, unit]) => (
        <div key={label} className={tile}>
          <Text variant="eyebrow">{label}</Text>
          <Text variant="numeric" className="mt-1 block text-xl font-semibold">
            {value} <Text as="span" tone="muted" size="sm">{unit}</Text>
          </Text>
        </div>
      ))}
    </Stack>
  ),
}

export const ResponsiveGrid: Story = {
  args: { columns: { base: 1, sm: 2, lg: 4 }, gap: 3 },
  render: (args) => (
    <Stack {...args}>
      {['NL', 'SE', 'BE', 'DE'].map((market) => (
        <div key={market} className={tile}>
          <Text variant="eyebrow">Market</Text>
          <Text weight="semibold">{market}</Text>
        </div>
      ))}
    </Stack>
  ),
}
