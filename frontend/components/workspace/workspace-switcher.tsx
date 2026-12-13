'use client'

import {
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  Link,
  Text,
} from '@/components/ui'
import { ChevronsUpDown, Plus, Check, Settings } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { useWorkspaceStore } from '@/stores/workspace-store'
import { WorkspaceAvatar } from './workspace-avatar'

export function WorkspaceSwitcher() {
  const { workspaces, activeWorkspaceId, setActiveWorkspace } = useWorkspaceStore()
  const active = workspaces.find((w) => w.id === activeWorkspaceId)

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          className={cn(
            // `active:scale-100` cancels the DS Button press scale: a selector trigger stays still.
            'group flex h-7 w-44 items-center justify-between gap-2 rounded-md border border-(--border-subtle) bg-(--surface-bg) px-2.5 text-left shadow-none active:scale-100 sm:w-48',
            'hover:bg-(--surface-subtle)',
          )}
          aria-label="Switch workspace"
        >
          <div className="flex min-w-0 items-center gap-2">
            {active ? (
              <WorkspaceAvatar name={active.name} size="sm" />
            ) : (
              <div
                className="flex size-5 shrink-0 items-center justify-center rounded-sm bg-(--border-subtle)"
                aria-hidden="true"
              />
            )}
            <div className="min-w-0">
              <Text truncate weight="medium" size="sm" tone="default">
                {active?.name ?? 'Select workspace'}
              </Text>
            </div>
          </div>
          <ChevronsUpDown
            className="size-3.5 shrink-0 text-(--text-soft) opacity-50 transition-opacity group-hover:opacity-80"
            aria-hidden="true"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="rounded-md p-1" align="end" sideOffset={6}>
        <DropdownMenuLabel>Workspaces</DropdownMenuLabel>

        {workspaces.length === 0 ? (
          <EmptyState size="compact" icon={null} title="No workspaces yet" />
        ) : (
          workspaces.map((ws) => {
            const isActive = ws.id === activeWorkspaceId
            return (
              <DropdownMenuItem
                key={ws.id}
                aria-current={isActive ? 'true' : undefined}
                onClick={() => setActiveWorkspace(ws.id)}
                className="flex cursor-pointer items-center gap-2"
              >
                <WorkspaceAvatar name={ws.name} size="sm" />
                <Text size="sm" weight={isActive ? 'medium' : 'normal'} truncate className="flex-1">
                  {ws.name}
                </Text>
                {isActive && (
                  <Check className="size-3.5 shrink-0 text-(--accent-text)" aria-hidden="true" />
                )}
              </DropdownMenuItem>
            )
          })
        )}

        <DropdownMenuSeparator className="my-1" />

        <DropdownMenuItem asChild>
          <Link
            href="/workspaces"
            animation="none"
            className="flex cursor-pointer items-center gap-2"
          >
            <Settings className="size-4 shrink-0" aria-hidden="true" />
            <Text size="sm">Manage workspace</Text>
          </Link>
        </DropdownMenuItem>

        <DropdownMenuItem asChild>
          <Link
            href="/workspaces?create=1"
            animation="none"
            className="flex cursor-pointer items-center gap-2"
          >
            <Plus className="size-4 shrink-0" aria-hidden="true" />
            <Text size="sm">New workspace</Text>
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
