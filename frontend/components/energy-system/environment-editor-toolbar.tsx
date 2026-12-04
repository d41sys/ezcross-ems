'use client'

import { ArrowLeft, BarChart3, BookTemplate, Download, MoreHorizontal, Pencil, Plus, Send, Trash2, Upload } from 'lucide-react'
import {
  Badge,
  type BadgeStatus,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Link,
  Text,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui'
import { cn } from '@/lib/utils'

/** 28 px controls with 8 px corners; on the canvas the bordered ones are filled with the ground. */
const CONTROL = 'h-7 gap-1.5 rounded-md px-2.5 text-sm font-medium [&_svg]:size-3.5'
const ON_CANVAS = 'bg-(--surface-bg) hover:bg-(--surface-subtle)'
const ICON_CONTROL = cn('size-7 rounded-md text-(--text-default) [&_svg]:size-3.5', ON_CANVAS)

interface EnvironmentEditorToolbarProps {
  title: string
  status: string
  /** The `?returnTo=` of the address: the page this environment was opened from, when it asked for a way back. */
  returnTo?: string
  runPanelOpen: boolean
  updatingStatus: boolean
  disabledRenaming?: boolean
  canCreateTemplate?: boolean
  onCreateTemplate: () => void
  onRunPanelToggle: () => void
  onCompareRunsOpen: () => void
  onStatusToggle: () => void
  onRename: () => void
  onImportMetadata: () => void
  onExportMetadata: () => void
  onDelete: () => void
}

/** The row floating at the top of the editor's canvas: the environment's status on the left, the actions on it on the right. */
export function EnvironmentEditorToolbar({
  title,
  status,
  returnTo,
  runPanelOpen,
  updatingStatus,
  disabledRenaming = false,
  canCreateTemplate = true,
  onCreateTemplate,
  onRunPanelToggle,
  onCompareRunsOpen,
  onStatusToggle,
  onRename,
  onImportMetadata,
  onExportMetadata,
  onDelete,
}: EnvironmentEditorToolbarProps) {
  const publishLabel = status.toLowerCase() === 'published' ? 'Move to draft' : 'Publish'
  // The address is user input: only a path on this site becomes a link.
  const backHref = returnTo?.startsWith('/') && !returnTo.startsWith('//') ? returnTo : undefined

  return (
    <TooltipProvider delayDuration={200}>
      <header className="pointer-events-none absolute top-3.5 right-2.5 left-[calc(var(--side-w)+0.5rem)] z-30 flex h-7 items-center gap-3 transition-[left] duration-200 ease-(--ease-out-soft) motion-reduce:transition-none *:pointer-events-auto">
        <div className="flex min-w-0 items-center gap-2">
          {backHref && (
            <Link href={backHref} animation="none" className={cn(CONTROL, ON_CANVAS, 'flex shrink-0 items-center border border-(--border-default) text-(--text-default)')}>
              <ArrowLeft aria-hidden="true" />
              Back
            </Link>
          )}
          {/* The header tab shows the name; here it is the page heading for screen readers. */}
          <Text as="h1" className="sr-only">
            {title}
          </Text>
          <Badge status={status.toLowerCase() as BadgeStatus} className="shrink-0 bg-(--surface-bg)" />
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-2">
          <Button variant="outline" size="bare" className={cn(CONTROL, ON_CANVAS)} aria-pressed={runPanelOpen} onClick={onRunPanelToggle}>
            <Plus aria-hidden="true" />
            <span className="max-sm:sr-only">New experiment</span>
          </Button>

          <DropdownMenu>
            <Tooltip>
              <TooltipTrigger asChild>
                <DropdownMenuTrigger asChild>
                  <Button variant="outline" size="bare" className={ICON_CONTROL} aria-label="More environment actions">
                    <MoreHorizontal aria-hidden="true" />
                  </Button>
                </DropdownMenuTrigger>
              </TooltipTrigger>
              <TooltipContent>More actions</TooltipContent>
            </Tooltip>
            <DropdownMenuContent align="end" sideOffset={6} className="min-w-48 [&_[role=menuitem]]:h-7 [&_[role=menuitem]]:min-h-7 [&_[role=menuitem]]:py-0">
              <DropdownMenuItem onClick={onCreateTemplate} disabled={!canCreateTemplate}>
                <BookTemplate aria-hidden="true" />
                Create template
              </DropdownMenuItem>
              <DropdownMenuItem onClick={onCompareRunsOpen}>
                <BarChart3 aria-hidden="true" />
                Compare runs
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuGroup>
                <DropdownMenuItem onClick={onRename} disabled={disabledRenaming}>
                  <Pencil aria-hidden="true" />
                  Rename
                </DropdownMenuItem>
                <DropdownMenuItem onClick={onImportMetadata}>
                  <Upload aria-hidden="true" />
                  Import metadata
                </DropdownMenuItem>
                <DropdownMenuItem onClick={onExportMetadata}>
                  <Download aria-hidden="true" />
                  Export metadata
                </DropdownMenuItem>
              </DropdownMenuGroup>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={onDelete} danger>
                <Trash2 aria-hidden="true" />
                Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          <Button size="bare" className={CONTROL} onClick={onStatusToggle} loading={updatingStatus}>
            {!updatingStatus && <Send aria-hidden="true" />}
            {updatingStatus ? 'Saving...' : publishLabel}
          </Button>
        </div>
      </header>
    </TooltipProvider>
  )
}
