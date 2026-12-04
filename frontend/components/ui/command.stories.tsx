import { useState } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { userEvent, within, screen } from 'storybook/test'
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandFooter,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from './command'
import { Button } from './button'
import { Kbd, KbdGroup } from './kbd'
import { CommandPalette, CommandPaletteProvider, useCommandPalette } from '@/components/command-palette'
import {
  Sun,
  Battery,
  Flame,
  Zap,
  Calculator,
  FileSpreadsheet,
  Settings,
  Search,
} from '@/components/ui/solar-icons'
import { Text } from './text'

const meta: Meta<typeof Command> = {
  title: 'Components/Command',
  component: Command,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Command>

export const EmbeddedPalette: Story = {
  name: 'Embedded Command Palette (Always Visible)',
  render: () => (
    <div className="flex justify-center p-6">
      <div className="w-full max-w-lg overflow-hidden rounded-md border border-(--border-default)">
        <Command>
          <CommandInput placeholder="Search energy assets, scenarios, dispatch models…" />
          <CommandList>
            <CommandEmpty>No matching assets or operations found.</CommandEmpty>
            <CommandGroup heading="Energy Assets">
              <CommandItem>
                <Sun className="size-4" />
                <Text as="span">Rooftop Solar Array C (145 kWp)</Text>
                <CommandShortcut>PV-01</CommandShortcut>
              </CommandItem>
              <CommandItem>
                <Battery className="size-4" />
                <Text as="span">Substation Battery BESS (500 kWh)</Text>
                <CommandShortcut>BAT-01</CommandShortcut>
              </CommandItem>
              <CommandItem>
                <Flame className="size-4" />
                <Text as="span">District Heat Pump Loop (350 kW_th)</Text>
                <CommandShortcut>HP-01</CommandShortcut>
              </CommandItem>
            </CommandGroup>

            <CommandSeparator />

            <CommandGroup heading="Simulation & Calculations">
              <CommandItem>
                <Zap className="size-4" />
                <Text as="span">Run 8,760h Hourly Dispatch Simulation</Text>
                <CommandShortcut>⌘R</CommandShortcut>
              </CommandItem>
              <CommandItem>
                <Calculator className="size-4" />
                <Text as="span">Calculate Net Present Value (NPV) & LCOE</Text>
                <CommandShortcut>⌘N</CommandShortcut>
              </CommandItem>
              <CommandItem>
                <FileSpreadsheet className="size-4" />
                <Text as="span">Export Dispatch Vector to CSV</Text>
                <CommandShortcut>⌘E</CommandShortcut>
              </CommandItem>
            </CommandGroup>
          </CommandList>
        </Command>
      </div>
    </div>
  ),
}

/** Reusable dialog parts: item `icon` / `description` slots and the `CommandFooter` hint row. */
export const DialogWithSlots: Story = {
  name: 'Dialog with Icon, Description & Footer',
  render: () => (
    <div className="min-h-[520px]">
      <CommandDialog open>
        <CommandInput placeholder="Search assets and actions…" />
        <CommandList>
          <CommandEmpty>No results found.</CommandEmpty>
          <CommandGroup heading="Energy Assets">
            <CommandItem icon={<Sun />} description="145 kWp rooftop array">
              Rooftop Solar Array C
            </CommandItem>
            <CommandItem icon={<Battery />} description="500 kWh substation storage">
              Substation Battery BESS
            </CommandItem>
          </CommandGroup>
          <CommandSeparator />
          <CommandGroup heading="Actions">
            <CommandItem icon={<Zap />} description="8,760h hourly dispatch">
              Run simulation
            </CommandItem>
            <CommandItem icon={<Settings />} description="Workspace and account">
              Open settings
            </CommandItem>
          </CommandGroup>
        </CommandList>
        <CommandFooter />
      </CommandDialog>
    </div>
  ),
}

function PaletteHarness({ initialOpen = true }: { initialOpen?: boolean }) {
  const [open, setOpen] = useState(initialOpen)
  return (
    <div className="flex min-h-[560px] items-start justify-center p-6">
      <Button variant="outline" onClick={() => setOpen(true)}>
        Open command palette
      </Button>
      <CommandPalette open={open} onOpenChange={setOpen} />
    </div>
  )
}

export const AppPalette: Story = {
  name: 'App Command Palette (Dialog)',
  render: () => <PaletteHarness initialOpen={true} />,
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/dashboard' } },
  },
}

export const AppPaletteFiltered: Story = {
  name: 'App Command Palette (Filtered)',
  render: () => <PaletteHarness initialOpen={true} />,
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/dashboard' } },
  },
  play: async () => {
    const input = await screen.findByRole('combobox')
    await userEvent.type(input, 'sched')
  },
}

export const AppPaletteNoResults: Story = {
  name: 'App Command Palette (No Results)',
  render: () => <PaletteHarness initialOpen={true} />,
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/dashboard' } },
  },
  play: async () => {
    const input = await screen.findByRole('combobox')
    await userEvent.type(input, 'heat pump tariff zzz')
  },
}

export const AppPaletteEnvironment: Story = {
  name: 'App Command Palette (Inside Environment)',
  render: () => <PaletteHarness initialOpen={true} />,
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/environments/42/simulations' } },
  },
}

function SearchTrigger() {
  const { openCommandPalette } = useCommandPalette()
  return (
    <div className="flex min-h-[560px] flex-col items-center gap-3 p-6">
      <Button variant="outline" className="w-72 justify-between" onClick={openCommandPalette}>
        <Text as="span" tone="muted" className="flex items-center gap-2">
          <Search className="size-4" aria-hidden="true" />
          Search routes and actions
        </Text>
        <KbdGroup>
          <Kbd>⌘</Kbd>
          <Kbd>K</Kbd>
        </KbdGroup>
      </Button>
      <Text size="xs" tone="muted">Click the trigger or press ⌘K / Ctrl+K anywhere.</Text>
    </div>
  )
}

export const ProviderTrigger: Story = {
  name: 'Provider with Trigger & ⌘K Shortcut',
  render: () => (
    <CommandPaletteProvider>
      <SearchTrigger />
    </CommandPaletteProvider>
  ),
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/dashboard' } },
  },
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: /search routes/i }))
  },
}
