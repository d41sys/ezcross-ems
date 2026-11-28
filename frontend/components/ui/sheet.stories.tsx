import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from './sheet'
import { Button } from './button'
import { Text } from './text'

const meta: Meta<typeof Sheet> = {
  title: 'Primitives/Overlays/Sheet',
  component: Sheet,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Sheet>

export const DefaultOpen: Story = {
  name: 'Default Open (Right Drawer)',
  render: () => (
    <Sheet defaultOpen>
      <SheetContent side="right">
        <SheetHeader>
          <SheetTitle>District Heating Thermal Storage</SheetTitle>
          <SheetDescription>
            Live telemetry and operational parameters for Central Buffer Tank #2.
          </SheetDescription>
        </SheetHeader>
        <div className="grid gap-4 py-4 text-sm">
          <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
            <Text variant="eyebrow">State of Charge</Text>
            <div className="mt-1 text-2xl font-semibold text-numeric text-(--accent-text)">
              84.2 %
            </div>
            <div className="text-xs text-(--text-soft)">Stored thermal energy: 14.8 MWh_th</div>
          </div>
          <div className="space-y-2">
            <div className="flex justify-between border-b border-(--border-subtle) py-1.5">
              <Text as="span" tone="soft">Flow Temperature</Text>
              <Text as="span" mono weight="medium">85.4 °C</Text>
            </div>
            <div className="flex justify-between border-b border-(--border-subtle) py-1.5">
              <Text as="span" tone="soft">Return Temperature</Text>
              <Text as="span" mono weight="medium">48.2 °C</Text>
            </div>
            <div className="flex justify-between border-b border-(--border-subtle) py-1.5">
              <Text as="span" tone="soft">Volume Capacity</Text>
              <Text as="span" mono weight="medium">180.0 m³</Text>
            </div>
            <div className="flex justify-between border-b border-(--border-subtle) py-1.5">
              <Text as="span" tone="soft">Loss Coefficient</Text>
              <Text as="span" mono weight="medium">0.38 W/(m²·K)</Text>
            </div>
          </div>
        </div>
        <SheetFooter>
          <Button variant="outline" size="sm">Download logs</Button>
          <Button size="sm">Recalibrate sensor</Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  ),
}

export const Sides: Story = {
  name: 'All Drawer Sides (Left, Right, Top, Bottom)',
  render: () => (
    <div className="flex flex-wrap gap-3 p-6">
      {(['right', 'left', 'top', 'bottom'] as const).map((side) => (
        <Sheet key={side}>
          <SheetTrigger asChild>
            <Button variant="outline" size="sm" className="capitalize">
              Open from {side}
            </Button>
          </SheetTrigger>
          <SheetContent side={side}>
            <SheetHeader>
              <SheetTitle className="capitalize">Slide in from {side}</SheetTitle>
              <SheetDescription>
                Overlay drawer sheet positioned at side=&quot;{side}&quot;.
              </SheetDescription>
            </SheetHeader>
            <div className="py-4 text-sm text-(--text-soft)">
              Grid flexibility reserve status: 4.2 MW upward, 3.8 MW downward reserve allocated.
            </div>
          </SheetContent>
        </Sheet>
      ))}
    </div>
  ),
}
