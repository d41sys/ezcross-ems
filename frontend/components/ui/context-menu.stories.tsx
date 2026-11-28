import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  ContextMenu,
  ContextMenuCheckboxItem,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuLabel,
  ContextMenuRadioGroup,
  ContextMenuRadioItem,
  ContextMenuSeparator,
  ContextMenuShortcut,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
  ContextMenuTrigger,
} from './context-menu'
import { Zap, Play, Pause, Trash2, Download, Sliders } from 'lucide-react'
import { Text } from './text'

const meta: Meta<typeof ContextMenu> = {
  title: 'Primitives/Overlays/ContextMenu',
  component: ContextMenu,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof ContextMenu>

export const AssetCardContextMenu: Story = {
  name: 'Right-Click Energy Asset Card',
  render: () => (
    <div className="flex h-72 items-center justify-center p-8">
      <ContextMenu>
        <ContextMenuTrigger className="flex h-36 w-80 cursor-context-menu flex-col justify-between rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-4 shadow-sm select-none">
          <div className="flex items-center justify-between">
            <Text variant="eyebrow">Substation Asset</Text>
            <Text as="span" size="xs" weight="medium" tone="success" className="rounded-full bg-(--success-surface) px-2 py-0.5 leading-normal">
              Online
            </Text>
          </div>
          <div>
            <div className="font-semibold text-(--text-default)">Battery BESS Nord-1</div>
            <div className="text-xs text-numeric text-(--text-soft)">
              Capacity: 500 kWh · SoC: 84.5%
            </div>
          </div>
          <div className="text-xs text-(--text-muted)">Right-click for asset menu</div>
        </ContextMenuTrigger>
        <ContextMenuContent className="min-w-56">
          <ContextMenuLabel>Battery Dispatch</ContextMenuLabel>
          <ContextMenuItem highlight>
            <Play className="size-4" />
            <Text as="span">Force Charge (100 kW)</Text>
            <ContextMenuShortcut>⌘⇧C</ContextMenuShortcut>
          </ContextMenuItem>
          <ContextMenuItem>
            <Pause className="size-4" />
            <Text as="span">Hold State of Charge</Text>
          </ContextMenuItem>

          <ContextMenuSeparator />

          <ContextMenuSub>
            <ContextMenuSubTrigger>
              <Sliders className="size-4" />
              <Text as="span">Operating Mode</Text>
            </ContextMenuSubTrigger>
            <ContextMenuSubContent className="w-48">
              <ContextMenuRadioGroup value="peak-shaving">
                <ContextMenuRadioItem value="peak-shaving">
                  <Text as="span">Peak Shaving</Text>
                </ContextMenuRadioItem>
                <ContextMenuRadioItem value="arbitrage">
                  <Text as="span">Price Arbitrage</Text>
                </ContextMenuRadioItem>
                <ContextMenuRadioItem value="self-consumption">
                  <Text as="span">PV Self-Consumption</Text>
                </ContextMenuRadioItem>
              </ContextMenuRadioGroup>
            </ContextMenuSubContent>
          </ContextMenuSub>

          <ContextMenuSeparator />

          <ContextMenuItem danger>
            <Trash2 className="size-4" />
            <Text as="span">Decommission Asset</Text>
            <ContextMenuShortcut>⌘ Del</ContextMenuShortcut>
          </ContextMenuItem>
        </ContextMenuContent>
      </ContextMenu>
    </div>
  ),
}
