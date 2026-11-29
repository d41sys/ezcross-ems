'use client'

import { Redo2, Undo2, LayoutGrid } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  Button,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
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

// Dock styling: segmented groups inside a floating bar (hairline ring, no shadow).
const EASE_OUT = 'cubic-bezier(0.32,0.72,0,1)'

const TOOL_BUTTON_CLASS =
  'flex size-7 items-center justify-center rounded-sm text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)'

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
          'flex items-center gap-1.5 rounded-lg bg-(--surface-bg) p-1 shadow-float',
          className,
        )}
        style={style}
        role="toolbar"
        aria-label="Canvas tools"
      >
        {/* Undo / Redo grouped segment */}
        <div className="flex shrink-0 items-center gap-0.5 rounded-md bg-(--surface-subtle) p-0.5">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="Undo"
                onClick={onUndo}
                disabled={!canUndo}
                className={cn(
                  TOOL_BUTTON_CLASS,
                  !canUndo && 'cursor-not-allowed opacity-40',
                )}
                style={{ transitionTimingFunction: EASE_OUT }}
              >
                <Undo2 size={16} aria-hidden />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Undo</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="Redo"
                onClick={onRedo}
                disabled={!canRedo}
                className={cn(
                  TOOL_BUTTON_CLASS,
                  !canRedo && 'cursor-not-allowed opacity-40',
                )}
                style={{ transitionTimingFunction: EASE_OUT }}
              >
                <Redo2 size={16} aria-hidden />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Redo</TooltipContent>
          </Tooltip>
        </div>

        {/* Organize grid */}
        {onOrganizeGrid && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="Organize grid layout"
                onClick={onOrganizeGrid}
                className={TOOL_BUTTON_CLASS}
                style={{ transitionTimingFunction: EASE_OUT }}
              >
                <LayoutGrid size={16} aria-hidden />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Organize: tidy auto-layout</TooltipContent>
          </Tooltip>
        )}
      </div>
    </TooltipProvider>
  )
}
