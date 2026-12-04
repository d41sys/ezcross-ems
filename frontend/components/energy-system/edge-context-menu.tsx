'use client'

import {
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  MapViewIcon,
  PlugWorkbenchIcon,
  Text,
  TrashWorkbenchIcon,
} from '@/components/ui'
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
      <Text as="span" size="xs" mono tone="soft" className="normal-case">{formatDistance(distance)}</Text>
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
          <MapViewIcon aria-hidden="true" />
          Add waypoint
        </DropdownMenuItem>
      )}
      {onSetCableType && (
        <DropdownMenuItem onSelect={handleCycleCableType} className="justify-between">
          <span className="flex items-center gap-2">
            <PlugWorkbenchIcon aria-hidden="true" />
            Cable type
          </span>
          {cableType && <Text as="span" size="xs" tone="muted" className="capitalize">{cableType}</Text>}
        </DropdownMenuItem>
      )}

      <DropdownMenuSeparator />

      <DropdownMenuItem danger onSelect={onDelete} className="justify-between">
        <span className="flex items-center gap-2">
          <TrashWorkbenchIcon aria-hidden="true" />
          Delete connection
        </span>
        <DropdownMenuShortcut>Del</DropdownMenuShortcut>
      </DropdownMenuItem>
    </FloatingMenu>
  )
}
