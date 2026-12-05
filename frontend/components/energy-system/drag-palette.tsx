'use client'

import {
  BuildingEnvIcon,
  SlidingHighlight,
  Text,
  TransformerWorkbenchIcon,
  type WorkbenchIcon,
} from '@/components/ui'

type DragNodeType = 'building' | 'transformer'

interface PaletteItem {
  type: DragNodeType
  label: string
  icon: WorkbenchIcon
}

const ITEMS: PaletteItem[] = [
  { type: 'building', label: 'Building', icon: BuildingEnvIcon },
  { type: 'transformer', label: 'Transformer', icon: TransformerWorkbenchIcon },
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
      className="group flex cursor-grab items-center gap-2.5 rounded-[7px] px-2 py-1.5 active:cursor-grabbing"
      title={`Drag to add ${item.label}`}
    >
      <div className="flex size-8 shrink-0 items-center justify-center rounded-[6px] border border-(--border-subtle) bg-(--surface-subtle) transition-colors group-hover:border-(--border-default)">
        <Icon className="size-4 text-(--text-soft) group-hover:text-(--accent-text)" aria-hidden="true" />
      </div>
      <Text as="span" size="xs" tone="soft" className="font-medium group-hover:text-(--text-default)">
        {item.label}
      </Text>
    </div>
  )
}

/** The components a user drags onto the diagram; the editor's tools strip shows them in its panel. */
export function PaletteItems() {
  return (
    <div className="relative isolate flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto p-2">
      <SlidingHighlight items="[data-palette-item]" className="rounded-[7px] bg-(--surface-subtle)" />
      {ITEMS.map((item) => (
        <DragItem key={item.type} item={item} />
      ))}
    </div>
  )
}
