import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { Popover, PopoverContent, PopoverTrigger } from './popover'
import { Button } from './button'
import { Text } from './text'

const meta: Meta<typeof Popover> = {
  title: 'Primitives/Overlays/Popover',
  component: Popover,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Popover>

export const DefaultOpen: Story = {
  name: 'Default Open (Always Visible)',
  render: () => (
    <div className="flex h-64 items-start justify-center pt-8">
      <Popover defaultOpen>
        <PopoverTrigger asChild>
          <Button variant="outline" size="sm">
            Tariff Breakdown: €169.70/MWh
          </Button>
        </PopoverTrigger>
        <PopoverContent align="center" className="w-80 space-y-3">
          <div className="space-y-1">
            <Text as="h4" size="sm" weight="semibold" leading="none">
              Electricity Cost Components
            </Text>
            <Text as="p" size="xs" tone="soft" leading="normal">
              Nord Pool EPEX NL zone spot price + transmission surcharges for 14:00–15:00.
            </Text>
          </div>
          <div className="space-y-1.5 border-t border-(--border-subtle) pt-2 text-xs">
            <div className="flex justify-between">
              <Text as="span" tone="soft">Day-ahead Spot Price</Text>
              <Text as="span" mono weight="medium">112.40 €/MWh</Text>
            </div>
            <div className="flex justify-between">
              <Text as="span" tone="soft">TenneT Grid Toll</Text>
              <Text as="span" mono weight="medium">42.10 €/MWh</Text>
            </div>
            <div className="flex justify-between">
              <Text as="span" tone="soft">Energy Tax & ODE</Text>
              <Text as="span" mono weight="medium">15.20 €/MWh</Text>
            </div>
            <div className="flex justify-between border-t border-(--border-subtle) pt-1.5 font-semibold">
              <Text as="span" weight="semibold">Total Delivered Price</Text>
              <Text as="span" mono tone="brand">169.70 €/MWh</Text>
            </div>
          </div>
        </PopoverContent>
      </Popover>
    </div>
  ),
}

export const FilterPopover: Story = {
  name: 'Asset Filter Popover',
  render: () => (
    <div className="flex h-48 items-start justify-center pt-8">
      <Popover>
        <PopoverTrigger asChild>
          <Button variant="outline" size="sm">Filter Assets</Button>
        </PopoverTrigger>
        <PopoverContent className="w-64 space-y-2">
          <Text variant="eyebrow">Asset Types</Text>
          <div className="space-y-1 text-sm">
            <Text as="label" className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" defaultChecked className="rounded border-(--border-subtle)" />
              <Text as="span">Solar PV Arrays</Text>
            </Text>
            <Text as="label" className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" defaultChecked className="rounded border-(--border-subtle)" />
              <Text as="span">Battery Energy Storage</Text>
            </Text>
            <Text as="label" className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" defaultChecked className="rounded border-(--border-subtle)" />
              <Text as="span">Heat Pump Plants</Text>
            </Text>
          </div>
        </PopoverContent>
      </Popover>
    </div>
  ),
}
