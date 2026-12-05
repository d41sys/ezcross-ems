'use client'

import { cn } from '@/lib/utils'
import {
  Button,
  GridLayoutIcon,
  RedoWorkbenchIcon,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
  UndoWorkbenchIcon,
} from '@/components/ui'

interface FloatingCanvasToolbarProps {
  onUndo?: () => void
  onRedo?: () => void
  canUndo?: boolean
  canRedo?: boolean
  onOrganizeGrid?: () => void
  className?: string
  style?: React.CSSProperties
}

const TOOL_BUTTON_CLASS =
  'flex size-6 items-center justify-center rounded-[6px] text-(--text-soft) transition-colors duration-150 hover:bg-(--surface-subtle) hover:text-(--text-default) [&_svg]:size-3.5'

export function FloatingCanvasToolbar({
  onUndo,
  onRedo,
  canUndo = false,
  canRedo = false,
  onOrganizeGrid,
  className,
  style,
}: FloatingCanvasToolbarProps) {
  return (
    <TooltipProvider delayDuration={200}>
      <div
        className={cn(
          'flex items-center gap-[2px] rounded-[9px] border border-(--border-default) bg-(--surface-bg) p-[2px] shadow-none',
          className,
        )}
        style={style}
        role="toolbar"
        aria-label="Canvas tools"
      >
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="bare"
              aria-label="Undo"
              onClick={onUndo}
              disabled={!canUndo}
              className={cn(TOOL_BUTTON_CLASS, !canUndo && 'cursor-not-allowed opacity-40')}
            >
              <UndoWorkbenchIcon aria-hidden="true" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Undo</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="bare"
              aria-label="Redo"
              onClick={onRedo}
              disabled={!canRedo}
              className={cn(TOOL_BUTTON_CLASS, !canRedo && 'cursor-not-allowed opacity-40')}
            >
              <RedoWorkbenchIcon aria-hidden="true" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Redo</TooltipContent>
        </Tooltip>

        {onOrganizeGrid && (
          <>
            <span aria-hidden="true" className="mx-0.5 h-3.5 w-px bg-(--border-subtle)" />
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="bare"
                  aria-label="Organize grid layout"
                  onClick={onOrganizeGrid}
                  className={TOOL_BUTTON_CLASS}
                >
                  <GridLayoutIcon aria-hidden="true" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>Organize: tidy auto-layout</TooltipContent>
            </Tooltip>
          </>
        )}
      </div>
    </TooltipProvider>
  )
}
