'use client'

import { Building2, CircuitBoard } from 'lucide-react'
import { Text } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'

type DragNodeType = 'building' | 'transformer'

interface PaletteItem {
  type: DragNodeType
  label: string
  icon: typeof Building2
}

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
      className="group flex cursor-grab items-center gap-3 rounded-md px-1.5 py-1.5 active:cursor-grabbing"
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

/** The components a user drags onto the diagram; the editor's tools strip shows them in its panel. */
export function PaletteItems() {
  return (
    <div className="relative isolate flex min-h-0 flex-1 flex-col overflow-y-auto p-1.5 pt-0">
      <SlidingHighlight items="[data-palette-item]" className="rounded-md bg-(--surface-subtle)" />
      {ITEMS.map((item) => (
        <DragItem key={item.type} item={item} />
      ))}
    </div>
  )
}
