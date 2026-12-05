'use client'

import {
  DiagramViewIcon,
  MapViewIcon,
  NetworkViewIcon,
  ToggleGroup,
  ToggleGroupItem,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui'
import { cn } from '@/lib/utils'

export type CanvasView = 'diagram' | 'map' | 'network'

const VIEWS = [
  { value: 'diagram', label: 'Diagram', hint: 'Diagram: edit the site', icon: DiagramViewIcon },
  { value: 'map', label: 'Map', hint: 'Map: the site where it stands', icon: MapViewIcon },
  { value: 'network', label: 'Network', hint: 'Network: the connection tree', icon: NetworkViewIcon },
] as const

interface CanvasViewToggleProps {
  view: CanvasView
  onViewChange: (view: CanvasView) => void
  className?: string
}

/** Switches what the canvas shows; the three views read the same site. */
export function CanvasViewToggle({ view, onViewChange, className }: CanvasViewToggleProps) {
  return (
    <TooltipProvider delayDuration={200}>
      <ToggleGroup
        type="single"
        size="sm"
        equalWidth
        value={view}
        // Radix sends '' when the pressed item is pressed again; a view is always selected.
        onValueChange={(value) => value && onViewChange(value as CanvasView)}
        aria-label="Canvas view"
        className={cn('border-(--border-default) bg-(--surface-bg)', className)}
      >
        {VIEWS.map(({ value, label, hint, icon: Icon }) => (
          <Tooltip key={value}>
            <TooltipTrigger asChild>
              <ToggleGroupItem value={value} aria-label={label}>
                <Icon aria-hidden="true" />
              </ToggleGroupItem>
            </TooltipTrigger>
            <TooltipContent side="top">{hint}</TooltipContent>
          </Tooltip>
        ))}
      </ToggleGroup>
    </TooltipProvider>
  )
}
