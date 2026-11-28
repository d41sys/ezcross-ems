'use client'

import { MapPin, Trash2, Cable } from 'lucide-react'
import { DropdownMenuItem, DropdownMenuSeparator, DropdownMenuShortcut, Text } from '@/components/ui'
import { formatDistance } from '@/lib/spatial-utils'
import { FloatingMenu } from './floating-menu'

interface EdgeContextMenuProps {
  x: number
  y: number
  edgeId: string
  distance?: number
  cableType?: 'overhead' | 'underground' | 'submarine'
  onDelete: () => void
  onAddWaypoint?: () => void
  onSetCableType?: (type: 'overhead' | 'underground' | 'submarine') => void
  onClose: () => void
}


export function EdgeContextMenu({
  x,
  y,
  edgeId,
  distance,
  cableType,
  onDelete,
  onAddWaypoint,
  onSetCableType,
  onClose,
}: EdgeContextMenuProps) {
  const distanceMeta =
    distance != null ? (
      <Text as="span" size="sm" mono tone="soft" className="normal-case">{formatDistance(distance)}</Text>
    ) : undefined

  const handleCycleCableType = () => {
    const next =
      cableType === 'overhead' ? 'underground' : cableType === 'underground' ? 'submarine' : 'overhead'
    onSetCableType?.(next)
  }

  return (
    <FloatingMenu
      x={x}
      y={y}
      title="Connection"
      titleMeta={distanceMeta}
      onClose={onClose}
      ariaLabel={`Connection ${edgeId} actions`}
      minWidthClass="min-w-[180px]"
    >
      {onAddWaypoint && (
        <DropdownMenuItem onSelect={onAddWaypoint}>
          <MapPin size={13} className="opacity-60" />
          <Text as="span" size="sm">Add waypoint</Text>
        </DropdownMenuItem>
      )}
      {onSetCableType && (
        <DropdownMenuItem onSelect={handleCycleCableType} className="justify-between">
          <div className="flex items-center gap-2">
            <Cable size={13} className="opacity-60" />
            <Text as="span" size="sm">Cable type</Text>
          </div>
          {cableType && <Text as="span" size="sm" tone="muted" className="capitalize">{cableType}</Text>}
        </DropdownMenuItem>
      )}

      <DropdownMenuSeparator />

      <DropdownMenuItem danger onSelect={onDelete} className="justify-between">
        <div className="flex items-center gap-2">
          <Trash2 size={13} />
          <Text as="span" size="sm">Delete connection</Text>
        </div>
        <DropdownMenuShortcut>Del</DropdownMenuShortcut>
      </DropdownMenuItem>
    </FloatingMenu>
  )
}
