'use client'

import { BookTemplate, Building2, LayoutGrid, Maximize, Users } from 'lucide-react'
import { DropdownMenuItem, DropdownMenuSeparator, DropdownMenuShortcut, Text } from '@/components/ui'
import { FloatingMenu } from './floating-menu'

interface CanvasContextMenuProps {
  x: number
  y: number
  onAddBuilding: () => void
  onOrganizeGrid?: () => void
  onOpenTemplates?: () => void
  onCreateLec?: () => void
  onZoomToFit?: () => void
  onClose: () => void
}

export function CanvasContextMenu({
  x,
  y,
  onAddBuilding,
  onOrganizeGrid,
  onOpenTemplates,
  onCreateLec,
  onZoomToFit,
  onClose,
}: CanvasContextMenuProps) {
  return (
    <FloatingMenu x={x} y={y} title="Canvas" onClose={onClose} ariaLabel="Canvas actions">
      <DropdownMenuItem onSelect={onAddBuilding}>
        <Building2 size={13} className="opacity-60" />
        <Text as="span" size="sm">Add building here</Text>
      </DropdownMenuItem>

      {onOpenTemplates && (
        <DropdownMenuItem onSelect={onOpenTemplates}>
          <BookTemplate size={13} className="opacity-60" />
          <Text as="span" size="sm">Templates…</Text>
        </DropdownMenuItem>
      )}

      {onOrganizeGrid && (
        <DropdownMenuItem onSelect={onOrganizeGrid}>
          <LayoutGrid size={13} className="opacity-60" />
          <Text as="span" size="sm">Organize grid</Text>
        </DropdownMenuItem>
      )}

      {onCreateLec && (
        <DropdownMenuItem onSelect={onCreateLec}>
          <Users size={13} className="opacity-60" />
          <Text as="span" size="sm">Create energy community</Text>
        </DropdownMenuItem>
      )}

      {onZoomToFit && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={onZoomToFit} className="justify-between">
            <div className="flex items-center gap-2">
              <Maximize size={13} className="opacity-60" />
              <Text as="span" size="sm">Zoom to fit</Text>
            </div>
            <DropdownMenuShortcut>⌘0</DropdownMenuShortcut>
          </DropdownMenuItem>
        </>
      )}
    </FloatingMenu>
  )
}
