import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DialogBody,
  ConfirmDialog,
} from './dialog'
import { Button } from './button'
import { Kbd, KbdGroup } from './kbd'
import { Text } from './text'

const meta: Meta<typeof Dialog> = {
  title: 'Primitives/Overlays/Dialog',
  component: Dialog,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Dialog>

export const DefaultOpen: Story = {
  name: 'Default Open (Always Visible)',
  render: () => (
    <Dialog defaultOpen>
      <DialogContent size="md">
        <DialogHeader>
          <DialogTitle>Configure Substation Parameters</DialogTitle>
          <DialogDescription>
            Update nominal voltage, transformer ratings, and grid connection limits for this feeder.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3 py-2">
          <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
            <div className="text-eyebrow text-(--text-muted)">Feeder 42 — North Sea Flex Lab</div>
            <div className="text-sm font-medium text-(--text-default)">Capacity: 1,250 kW · 10 kV Medium Voltage</div>
          </div>
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline" size="sm">
              <Text as="span" size="xs">Cancel</Text>
              <Kbd>Esc</Kbd>
            </Button>
          </DialogClose>
          <Button size="sm">
            <Text as="span" size="xs">Save Configuration</Text>
            <KbdGroup>⌘ Enter</KbdGroup>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  ),
}

export const ConfirmDestructive: Story = {
  name: 'ConfirmDialog (Destructive Action)',
  render: () => (
    <ConfirmDialog
      open={true}
      onOpenChange={() => {}}
      title="Delete Energy Community Asset"
      itemKind="Battery Storage"
      itemName="BESS-Substation-Nord-500kWh"
      consequence="All historical charge/discharge logs and flexibility forecast schedules associated with this battery will be purged from the active optimization model."
      confirmLabel="Delete asset"
      cancelLabel="Keep asset"
      onConfirm={() => {}}
    />
  ),
}

export const ConfirmTypeToConfirm: Story = {
  name: 'ConfirmDialog (Type to Confirm)',
  render: () => (
    <ConfirmDialog
      open={true}
      onOpenChange={() => {}}
      title="Delete Entire Project Environment"
      itemKind="Environment"
      itemName="Eindhoven District 4"
      consequence="This permanently wipes all 12 assets, 8 load profiles, and 34 simulation runs."
      confirmWord="Eindhoven District 4"
      confirmLabel="Delete permanently"
      onConfirm={() => {}}
    />
  ),
}

export const WithScrollableBody: Story = {
  name: 'With Scroll Area (DialogBody)',
  render: () => (
    <Dialog defaultOpen>
      <DialogContent size="lg">
        <DialogHeader>
          <DialogTitle>Hourly Dispatch Schedule (8,760 Hours)</DialogTitle>
          <DialogDescription>
            Optimized battery charge/discharge profiles for scenario “Zero Carbon 2030”.
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="flex flex-col gap-2">
            {Array.from({ length: 15 }).map((_, i) => (
              <div
                key={i}
                className="flex items-center justify-between rounded-lg border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2 text-xs"
              >
                <Text as="span" size="xs" tone="muted" className="font-mono leading-normal">Hour {String(i + 1).padStart(4, '0')}</Text>
                <Text as="span" size="xs" mono leading="normal">P_grid: +{(Math.random() * 50).toFixed(1)} kW</Text>
                <Text as="span" size="xs" mono tone="brand" leading="normal">SoC: {(50 + Math.random() * 45).toFixed(1)}%</Text>
              </div>
            ))}
          </div>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline" size="sm">Close</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  ),
}
