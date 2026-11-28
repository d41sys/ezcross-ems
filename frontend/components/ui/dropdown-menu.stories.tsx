import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from './dropdown-menu'
import { Button } from './button'
import { Text } from './text'
import {
  Download,
  FileSpreadsheet,
  Trash2,
  Zap,
  Sparkles,
  ChevronDown,
} from 'lucide-react'

const meta: Meta<typeof DropdownMenu> = {
  title: 'Primitives/Overlays/DropdownMenu',
  component: DropdownMenu,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof DropdownMenu>

export const DefaultOpen: Story = {
  name: 'Default Open with All Features',
  render: () => (
    <div className="flex h-96 items-start justify-center pt-6">
      <DropdownMenu open>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="sm">
            <Text as="span" size="xs">Asset Actions</Text>
            <ChevronDown className="size-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="min-w-64" align="start">
          <DropdownMenuLabel>Simulation Controls</DropdownMenuLabel>
          <DropdownMenuItem highlight>
            <Sparkles className="size-4" />
            <Text as="span">Optimize Microgrid (500 kWp)</Text>
            <DropdownMenuShortcut>⌘O</DropdownMenuShortcut>
          </DropdownMenuItem>
          <DropdownMenuItem>
            <Zap className="size-4" />
            <Text as="span">Run 8,760h Dispatch</Text>
            <DropdownMenuShortcut>⌘R</DropdownMenuShortcut>
          </DropdownMenuItem>

          <DropdownMenuSeparator />

          <DropdownMenuLabel>Export & Reports</DropdownMenuLabel>
          <DropdownMenuSub>
            <DropdownMenuSubTrigger>
              <Download className="size-4" />
              <Text as="span">Export Timeseries</Text>
            </DropdownMenuSubTrigger>
            <DropdownMenuSubContent className="min-w-48">
              <DropdownMenuItem>
                <FileSpreadsheet className="size-4" />
                <Text as="span">CSV Format (NL Hourly)</Text>
              </DropdownMenuItem>
              <DropdownMenuItem>
                <FileSpreadsheet className="size-4" />
                <Text as="span">JSON Vector (SE3)</Text>
              </DropdownMenuItem>
            </DropdownMenuSubContent>
          </DropdownMenuSub>

          <DropdownMenuSeparator />

          <DropdownMenuLabel>Display Layers</DropdownMenuLabel>
          <DropdownMenuCheckboxItem checked>
            <Text as="span">Solar PV Generation (kWp)</Text>
          </DropdownMenuCheckboxItem>
          <DropdownMenuCheckboxItem checked>
            <Text as="span">BESS State of Charge (kWh)</Text>
          </DropdownMenuCheckboxItem>
          <DropdownMenuCheckboxItem checked={false}>
            <Text as="span">Grid Curtailment Events</Text>
          </DropdownMenuCheckboxItem>

          <DropdownMenuSeparator />

          <DropdownMenuItem danger>
            <Trash2 className="size-4" />
            <Text as="span">Delete Scenario</Text>
            <DropdownMenuShortcut>⌘ Del</DropdownMenuShortcut>
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  ),
}
