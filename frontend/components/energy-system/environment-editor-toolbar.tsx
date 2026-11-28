'use client'

import {
  BarChart3,
  Check,
  ChevronDown,
  Download,
  Eye,
  MoreHorizontal,
  Pencil,
  Plus,
  Search,
  Send,
  Trash2,
  Upload,
} from 'lucide-react'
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
  Kbd,
  Text,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui'
import { cn } from '@/lib/utils'

/** 28 px controls with 8 px corners: the workbench top bar's one control size. */
const CONTROL = 'h-7 gap-1.5 rounded-md px-2.5 text-sm font-medium [&_svg]:size-3.5'
const ICON_CONTROL = 'size-7 rounded-md text-(--text-default) [&_svg]:size-3.5'

interface EnvironmentEditorToolbarProps {
  title: string
  status: string
  /** The Home and environment tabs; they sit where a back link would. */
  tabs: React.ReactNode
  /** Every environment the user can switch to; the current one is marked by `currentId`. */
  environments: Array<{ id: number; name: string }>
  currentId: number
  runPanelOpen: boolean
  updatingStatus: boolean
  disabledRenaming?: boolean
  onEnvironmentSelect: (id: number) => void
  onSearchOpen: () => void
  onRunPanelToggle: () => void
  onVisualizationOpen: () => void
  onCompareRunsOpen: () => void
  onStatusToggle: () => void
  onRename: () => void
  onImportMetadata: () => void
  onExportMetadata: () => void
  onDelete: () => void
}

export function EnvironmentEditorToolbar({
  title,
  status,
  tabs,
  environments,
  currentId,
  runPanelOpen,
  updatingStatus,
  disabledRenaming = false,
  onEnvironmentSelect,
  onSearchOpen,
  onRunPanelToggle,
  onVisualizationOpen,
  onCompareRunsOpen,
  onStatusToggle,
  onRename,
  onImportMetadata,
  onExportMetadata,
  onDelete,
}: EnvironmentEditorToolbarProps) {
  const publishLabel = status.toLowerCase() === 'published' ? 'Move to draft' : 'Publish'

  return (
    <TooltipProvider delayDuration={200}>
      <header className="grid h-12 shrink-0 grid-cols-[minmax(0,1fr)_minmax(0,375px)_minmax(0,1fr)] items-center gap-3 px-3.5">
        <div className="flex min-w-0 items-center gap-1.5">
          {tabs}
          <Text as="h1" className="sr-only">
            {title}
          </Text>
          <DropdownMenu>
            <Tooltip>
              <TooltipTrigger asChild>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="bare" className={cn(ICON_CONTROL, 'size-6 shrink-0 text-(--text-muted)')} aria-label="Switch environment">
                    <ChevronDown aria-hidden="true" />
                  </Button>
                </DropdownMenuTrigger>
              </TooltipTrigger>
              <TooltipContent>Switch environment</TooltipContent>
            </Tooltip>
            <DropdownMenuContent align="start" sideOffset={6} className="max-h-80 min-w-56 overflow-y-auto">
              {environments.map((environment) => (
                <DropdownMenuItem
                  key={environment.id}
                  aria-current={environment.id === currentId ? 'page' : undefined}
                  onClick={() => onEnvironmentSelect(environment.id)}
                >
                  <span className="min-w-0 flex-1 truncate">{environment.name}</span>
                  {environment.id === currentId && <Check className="size-3.5 text-(--text-muted)" aria-hidden="true" />}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
          <Badge status={status.toLowerCase() as BadgeStatus} className="shrink-0" />
        </div>

        <Button
          variant="secondary"
          size="bare"
          onClick={onSearchOpen}
          className="h-7 w-full justify-start gap-2 rounded-md px-2.5 text-sm font-normal text-(--text-muted) [&_svg]:size-3.5"
        >
          <Search aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate text-left">Search routes and actions</span>
          <Kbd className="h-[18px] bg-(--surface-bg) text-2xs">⌘K</Kbd>
        </Button>

        <div className="flex min-w-0 items-center justify-end gap-2">
          <Button variant="outline" size="bare" className={CONTROL} aria-pressed={runPanelOpen} onClick={onRunPanelToggle}>
            <Plus aria-hidden="true" />
            New run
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
            <DropdownMenuContent align="end" sideOffset={6} className="min-w-48">
              <DropdownMenuGroup>
                <DropdownMenuItem onClick={onVisualizationOpen}>
                  <Eye aria-hidden="true" />
                  Visualization
                </DropdownMenuItem>
                <DropdownMenuItem onClick={onCompareRunsOpen}>
                  <BarChart3 aria-hidden="true" />
                  Compare runs
                </DropdownMenuItem>
              </DropdownMenuGroup>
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
