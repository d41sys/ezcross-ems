import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { HelpCircle } from '@/components/ui/solar-icons'
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
  TooltipTitle,
  TooltipDescription,
} from './tooltip'
import { Button } from './button'
import { Text } from './text'

const meta: Meta<typeof Tooltip> = {
  title: 'Primitives/Overlays/Tooltip',
  component: Tooltip,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof Tooltip>

export const DefaultOpen: Story = {
  name: 'Default Open (Always Visible)',
  render: () => (
    <div className="flex h-32 items-center justify-center p-8">
      <TooltipProvider delayDuration={0}>
        <Tooltip defaultOpen>
          <TooltipTrigger asChild>
            <Button variant="outline" size="sm">Battery Degradation Limit</Button>
          </TooltipTrigger>
          <TooltipContent side="top">
            Threshold set to 80% state-of-health before battery warranty replacement flag triggers.
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    </div>
  ),
}

export const RichContent: Story = {
  name: 'Rich Content (Title + Body)',
  render: () => (
    <div className="flex h-36 items-center justify-center p-8">
      <TooltipProvider delayDuration={0}>
        <Tooltip defaultOpen>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="bare"
              size="bare"
              className="inline-flex items-center gap-1.5 rounded-md border border-(--border-subtle) px-3 py-1.5 text-xs font-normal text-(--text-default)"
            >
              <Text as="span" size="xs">CoP Factor: 3.8</Text>
              <HelpCircle className="size-3.5 text-(--text-muted)" />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom" className="max-w-xs space-y-1">
            <TooltipTitle>Coefficient of Performance</TooltipTitle>
            <TooltipDescription>
              Heat output divided by electrical work at 7°C ambient air temperature. Measured per EN 14511.
            </TooltipDescription>
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    </div>
  ),
}

export const Placements: Story = {
  name: 'All Placements',
  render: () => (
    <TooltipProvider delayDuration={100}>
      <div className="flex flex-wrap items-center justify-center gap-6 p-12">
        {(['top', 'right', 'bottom', 'left'] as const).map((side) => (
          <Tooltip key={side}>
            <TooltipTrigger asChild>
              <Button variant="secondary" size="sm" className="capitalize">
                {side}
              </Button>
            </TooltipTrigger>
            <TooltipContent side={side}>
              Energy dispatch calculated for side=&quot;{side}&quot;
            </TooltipContent>
          </Tooltip>
        ))}
      </div>
    </TooltipProvider>
  ),
}
