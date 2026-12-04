'use client'

import {
  BuildingEnvIcon,
  CommunityEnvIcon,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  FitCanvasIcon,
  GridLayoutIcon,
  TemplatesWorkbenchIcon,
} from '@/components/ui'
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
        <BuildingEnvIcon aria-hidden="true" />
        Add building here
      </DropdownMenuItem>

      {onOpenTemplates && (
        <DropdownMenuItem onSelect={onOpenTemplates}>
          <TemplatesWorkbenchIcon aria-hidden="true" />
          Templates…
        </DropdownMenuItem>
      )}

      {onOrganizeGrid && (
        <DropdownMenuItem onSelect={onOrganizeGrid}>
          <GridLayoutIcon aria-hidden="true" />
          Organize grid
        </DropdownMenuItem>
      )}

      {onCreateLec && (
        <DropdownMenuItem onSelect={onCreateLec}>
          <CommunityEnvIcon aria-hidden="true" />
          Create energy community
        </DropdownMenuItem>
      )}

      {onZoomToFit && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={onZoomToFit} className="justify-between">
            <span className="flex items-center gap-2">
              <FitCanvasIcon aria-hidden="true" />
              Zoom to fit
            </span>
            <DropdownMenuShortcut>⌘0</DropdownMenuShortcut>
          </DropdownMenuItem>
        </>
      )}
    </FloatingMenu>
  )
}
