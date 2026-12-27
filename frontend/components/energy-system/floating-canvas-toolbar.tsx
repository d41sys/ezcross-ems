'use client'

import { Activity, LayoutGrid } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import {
  Button,
  RedoWorkbenchIcon,
  Text,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
  UndoWorkbenchIcon,
} from '@/components/ui'

export interface FloatingCanvasToolbarProps {
  onUndo?: () => void
  onRedo?: () => void
  canUndo?: boolean
  canRedo?: boolean
  showHistory?: boolean
  onOrganizeGrid?: () => void
  onAutoLayout?: () => void
  showResultsOverlay?: boolean
  hasResultsData?: boolean
  onToggleResultsOverlay?: () => void
  className?: string
  style?: React.CSSProperties
}

/** 28px height, 8px corners per DESIGN.md. */
const ICON_TOOL_BUTTON_CLASS =
  'flex size-7 items-center justify-center rounded-[8px] text-(--text-soft) transition-colors duration-150 hover:bg-(--surface-subtle) hover:text-(--text-default) [&_svg]:size-3.5'

/** In a container too narrow for the words, the button is its icon alone, a 28px square like its neighbours. */
const LABEL_TOOL_BUTTON_CLASS =
  'flex h-7 items-center gap-1.5 rounded-[8px] px-2.5 @max-[21rem]:px-[7px] text-[13px] font-medium text-(--text-soft) transition-colors duration-150 hover:bg-(--surface-subtle) hover:text-(--text-default) [&_svg]:size-3.5'

export function FloatingCanvasToolbar({
  onUndo,
  onRedo,
  canUndo = false,
  canRedo = false,
  showHistory = true,
  onOrganizeGrid,
  onAutoLayout,
  showResultsOverlay = false,
  hasResultsData = false,
  onToggleResultsOverlay,
  className,
  style,
}: FloatingCanvasToolbarProps) {
  const handleAutoLayout = onAutoLayout ?? onOrganizeGrid
  const showAutoLayout = Boolean(handleAutoLayout)
  const showResultsToggle = Boolean(onToggleResultsOverlay)

  return (
    <TooltipProvider delayDuration={200}>
      <div
        className={cn(
          'flex items-center gap-1 rounded-[12px] border border-(--border-default) bg-(--surface-bg) p-1 shadow-none',
          className,
        )}
        style={style}
        role="toolbar"
        aria-label="Canvas tools"
      >
        {showHistory && (
          <>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="bare"
                  aria-label="Undo"
                  onClick={onUndo}
                  disabled={!canUndo}
                  className={cn(ICON_TOOL_BUTTON_CLASS, !canUndo && 'cursor-not-allowed opacity-40')}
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
                  className={cn(ICON_TOOL_BUTTON_CLASS, !canRedo && 'cursor-not-allowed opacity-40')}
                >
                  <RedoWorkbenchIcon aria-hidden="true" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>Redo</TooltipContent>
            </Tooltip>
          </>
        )}

        {showHistory && (showAutoLayout || showResultsToggle) && (
          <span aria-hidden="true" className="mx-0.5 h-4 w-px bg-(--border-subtle)" />
        )}

        {showAutoLayout && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="bare"
                aria-label="Auto layout"
                onClick={handleAutoLayout}
                className={LABEL_TOOL_BUTTON_CLASS}
              >
                <LayoutGrid aria-hidden="true" />
                <Text as="span" className="text-[13px] font-medium text-current @max-[21rem]:hidden">
                  Auto layout
                </Text>
              </Button>
            </TooltipTrigger>
            <TooltipContent>Arrange schematic into non-overlapping hierarchy tiers</TooltipContent>
          </Tooltip>
        )}

        {showResultsToggle && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="inline-flex">
                <Button
                  type="button"
                  variant="ghost"
                  size="bare"
                  aria-label="Results overlay"
                  aria-pressed={showResultsOverlay && hasResultsData}
                  disabled={!hasResultsData}
                  onClick={onToggleResultsOverlay}
                  className={cn(
                    LABEL_TOOL_BUTTON_CLASS,
                    showResultsOverlay &&
                      hasResultsData &&
                      'bg-(--interactive-selected-bg) text-(--accent-text) hover:bg-(--interactive-selected-bg) hover:text-(--accent-text)',
                    !hasResultsData && 'cursor-not-allowed opacity-45',
                  )}
                >
                  <Activity aria-hidden="true" />
                  <Text as="span" className="text-[13px] font-medium text-current @max-[21rem]:hidden">
                    Results overlay
                  </Text>
                </Button>
              </span>
            </TooltipTrigger>
            <TooltipContent>
              {hasResultsData
                ? showResultsOverlay
                  ? 'Hide simulation results from diagram'
                  : 'Show simulation results on diagram'
                : 'No simulation results yet — run a simulation to inspect flows on the diagram'}
            </TooltipContent>
          </Tooltip>
        )}
      </div>
    </TooltipProvider>
  )
}
