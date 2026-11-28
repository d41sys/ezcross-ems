'use client'

import { useEffect, useState } from 'react'
import { Building2, CircuitBoard, LayoutList } from 'lucide-react'
import { Button, Text, Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { cn } from '@/lib/utils'

type DragNodeType = 'building' | 'transformer'

interface PaletteItem {
  type: DragNodeType
  label: string
  icon: typeof Building2
}

// Soft-borderless design language (mirrors EditorDock + floating-menu):
const EASE_OUT = 'cubic-bezier(0.32,0.72,0,1)'
const EASE_SPRING = 'cubic-bezier(0.34, 1.56, 0.64, 1)'
const PANEL_SURFACE = 'var(--surface-bg)'
const PANEL_BORDER = '1px solid var(--border-subtle)'

const ITEMS: PaletteItem[] = [
  { type: 'building', label: 'Building', icon: Building2 },
  { type: 'transformer', label: 'Transformer', icon: CircuitBoard },
]

function DragItem({ item }: { item: PaletteItem }) {
  const Icon = item.icon

  const handleDragStart = (e: React.DragEvent) => {
    e.dataTransfer.setData('application/ezcross-node-type', item.type)
    e.dataTransfer.effectAllowed = 'copy'
  }

  return (
    <div
      draggable
      onDragStart={handleDragStart}
      data-palette-item=""
      className="group flex cursor-grab items-center gap-3 rounded-lg px-1.5 py-1.5 active:cursor-grabbing"
      title={`Drag to add ${item.label}`}
    >
      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-(--surface-subtle) transition-colors group-hover:bg-(--border-subtle)">
        <Icon size={16} className="text-(--text-soft)" />
      </div>
      <Text as="span" size="sm" tone="soft" className="font-medium group-hover:text-(--text-default)">
        {item.label}
      </Text>
    </div>
  )
}

interface DragPaletteProps {
  className?: string
  style?: React.CSSProperties
  closeSignal?: number
}

export function DragPalette({ className, style, closeSignal }: DragPaletteProps) {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    /* eslint-disable react-hooks/set-state-in-effect */
    if (closeSignal !== undefined) setOpen(false)
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [closeSignal])

  return (
    <TooltipProvider delayDuration={200}>
      {/* The page places this wrapper; panel and button share its top-left corner. */}
      <div className={cn('pointer-events-none relative size-[34px] shrink-0', className)} style={style}>
      {/* Expanded panel — anchored to the top-left corner; grows out of the rail.
          pl-10 matches the rail width so content isn't hidden behind it. */}
      <div
        aria-hidden={!open}
        className="pointer-events-auto absolute left-0 top-0 z-30 w-52 origin-top-left rounded-lg shadow-float"
        style={{
          transformOrigin: '0 0',
          opacity: open ? 1 : 0,
          transform: open ? 'scale(1)' : 'scale(0.4)',
          pointerEvents: open ? 'auto' : 'none',
          transition: `opacity 520ms ${EASE_OUT}, transform 320ms ${EASE_SPRING}`,
        }}
      >
        <div
          className="flex flex-col rounded-lg pb-2 pl-10"
          style={{ background: PANEL_SURFACE }}
        >
          <div className="flex items-start gap-2 pb-3 pt-3 pl-5">
            <Text as="span" size="sm" className="font-semibold">Components</Text>
          </div>
          <div className="relative isolate flex flex-col gap-0 max-h-[400px] overflow-y-auto p-1 pt-0">
            <SlidingHighlight items="[data-palette-item]" className="rounded-lg bg-(--surface-subtle)" />
            {ITEMS.map((item) => (
              <DragItem key={item.type} item={item} />
            ))}
          </div>
        </div>
      </div>

      {/* Single icon button — anchored to the SAME top-left corner as the panel,
          one z-level above, so it overlays the panel's top-left edge. */}
      <div
        className="pointer-events-auto absolute left-0 top-0 z-40 flex flex-col p-0.5"
        style={{
          background: open ? 'transparent' : PANEL_SURFACE,
          border: open ? '1px solid transparent' : PANEL_BORDER,
          borderRadius: 'var(--radius-md)',
          transition: `background-color 320ms ${EASE_OUT}, border-color 320ms ${EASE_OUT}`,
        }}
      >
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setOpen(!open)}
              aria-label="Components"
              aria-pressed={open}
              title="Components"
              className="flex size-7 items-center justify-center rounded-[6px] transition-[background-color,color] duration-150 ease-out hover:bg-(--surface-subtle)"
              style={{
                background: open ? 'var(--interactive-selected-bg)' : undefined,
                color: open ? 'var(--interactive-primary-bg)' : 'var(--text-muted)',
              }}
            >
              <LayoutList size={15} />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="right">Components</TooltipContent>
        </Tooltip>
      </div>
      </div>
    </TooltipProvider>
  )
}
