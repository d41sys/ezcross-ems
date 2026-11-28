'use client'

import { useRouter } from 'next/navigation'
import { signOut } from 'next-auth/react'
import { BookText, ChevronsUpDown, Command, Laptop, LogOut, Moon, Settings, Sun } from 'lucide-react'
import { useTheme, type Theme } from '@/components/providers/theme-provider'
import {
  Avatar,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
  Text,
  ToggleGroup,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { useCommandPalette } from '@/components/command-palette'
import { openPanel } from './side-panels'
import { useWorkspaceStore } from '@/stores/workspace-store'
import { WorkspaceAvatar } from '@/components/workspace/workspace-avatar'

export interface UserMenuProps {
  userName?: string
  userEmail?: string
  /** Extra classes for the trigger (the topbar passes its shared control height/hover rules). */
  className?: string
}

const THEME_OPTIONS: { value: Theme; label: string; icon: React.ReactNode }[] = [
  { value: 'light', label: 'Light', icon: <Sun aria-hidden="true" /> },
  { value: 'dark', label: 'Dark', icon: <Moon aria-hidden="true" /> },
  { value: 'system', label: 'System', icon: <Laptop aria-hidden="true" /> },
]

/**
 * Account menu: identity header, active workspace, theme switch, settings/docs/search shortcuts
 * and sign out. Built on the DS DropdownMenu, so the hover box glides between items.
 */
export function UserMenu({ userName, userEmail, className }: UserMenuProps) {
  const router = useRouter()
  const { theme, setTheme } = useTheme()
  const { openCommandPalette } = useCommandPalette()
  const workspace = useWorkspaceStore((s) => s.workspaces.find((w) => w.id === s.activeWorkspaceId))
  const name = userName || 'User'

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="bare"
          className={cn('group h-8 gap-2 rounded-md pr-1.5 pl-1 active:scale-100', className)}
          aria-label="User menu"
        >
          <Avatar name={name} size="xs" />
          <Text as="span" size="sm" weight="medium" tone="soft" truncate className="hidden max-w-28 group-hover:text-(--text-default) sm:block">
            {name}
          </Text>
          <ChevronsUpDown className="hidden size-3.5 text-(--text-muted) sm:block" aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" sideOffset={6} className="min-w-64 p-1.5">
        <div className="flex items-center gap-3 px-2 pt-1.5 pb-2.5">
          <Avatar name={name} size="md" />
          <div className="flex min-w-0 flex-col">
            <Text size="sm" weight="semibold" leading="snug" truncate>
              {name}
            </Text>
            {userEmail && (
              <Text size="xs" tone="soft" truncate>
                {userEmail}
              </Text>
            )}
          </div>
        </div>

        <DropdownMenuSeparator />

        <DropdownMenuItem onSelect={() => router.push('/workspaces')} className="gap-2.5">
          {workspace ? (
            <WorkspaceAvatar name={workspace.name} size="sm" />
          ) : (
            <div className="size-5 shrink-0 rounded-sm bg-(--border-subtle)" aria-hidden="true" />
          )}
          <div className="flex min-w-0 flex-col">
            <Text as="span" variant="eyebrow" size="sm">
              Workspace
            </Text>
            <Text as="span" size="sm" weight="medium" truncate>
              {workspace?.name ?? 'No workspace selected'}
            </Text>
          </div>
        </DropdownMenuItem>

        <DropdownMenuSeparator />

        {/* Arrow keys move between theme options instead of menu items. */}
        <div
          className="flex items-center justify-between gap-4 px-2 py-1.5"
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') e.stopPropagation()
          }}
        >
          <Text as="span" size="sm" tone="soft">
            Theme
          </Text>
          <ToggleGroup
            size="sm"
            aria-label="Theme"
            value={theme}
            onChange={(next) => setTheme(next)}
            options={THEME_OPTIONS}
          />
        </div>

        <DropdownMenuSeparator />

        <DropdownMenuGroup>
          <DropdownMenuItem onSelect={() => router.push('/dashboard/settings')}>
            <Settings aria-hidden="true" />
            Settings
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => openPanel('docs')}>
            <BookText aria-hidden="true" />
            Docs
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => openCommandPalette()}>
            <Command aria-hidden="true" />
            Command palette
            <DropdownMenuShortcut>⌘K</DropdownMenuShortcut>
          </DropdownMenuItem>
        </DropdownMenuGroup>

        <DropdownMenuSeparator />

        <DropdownMenuItem danger onSelect={() => signOut({ redirectTo: '/auth/login' })}>
          <LogOut aria-hidden="true" />
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
