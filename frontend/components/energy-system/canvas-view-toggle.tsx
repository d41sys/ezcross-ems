'use client'

import { Box, DraftingCompass, Network } from 'lucide-react'
import { ToggleGroup, ToggleGroupItem, Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui'

export type CanvasView = 'diagram' | 'isometric' | 'network'

const VIEWS = [
  { value: 'diagram', label: 'Diagram', hint: 'Diagram: edit the site', icon: DraftingCompass },
  { value: 'isometric', label: 'Isometric', hint: 'Isometric: look at the site', icon: Box },
  { value: 'network', label: 'Network', hint: 'Network: the connection tree', icon: Network },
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
        value={view}
        // Radix sends '' when the pressed item is pressed again; a view is always selected.
        onValueChange={(value) => value && onViewChange(value as CanvasView)}
        aria-label="Canvas view"
        className={className}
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
