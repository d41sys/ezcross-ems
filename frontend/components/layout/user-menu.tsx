'use client'

import { useRouter } from 'next/navigation'
import { signOut } from 'next-auth/react'
import { useTheme, type Theme } from '@/components/providers/theme-provider'
import {
  Avatar,
  Button,
  CheckWorkbenchIcon,
  CommunityEnvIcon,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
  LogoutWorkbenchIcon,
  MoonWorkbenchIcon,
  PlusWorkbenchIcon,
  SettingsWorkbenchIcon,
  SunWorkbenchIcon,
  SwitchWorkspaceIcon,
  SystemThemeIcon,
  Text,
  ToggleGroup,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { useWorkspaceStore } from '@/stores/workspace-store'
import { WorkspaceAvatar } from '@/components/workspace/workspace-avatar'

export interface UserMenuProps {
  userName?: string
  userEmail?: string
  /** Extra classes for the trigger. */
  className?: string
}

const THEME_OPTIONS: { value: Theme; label: string; icon: React.ReactNode }[] = [
  { value: 'light', label: 'Light', icon: <SunWorkbenchIcon aria-hidden="true" /> },
  { value: 'dark', label: 'Dark', icon: <MoonWorkbenchIcon aria-hidden="true" /> },
  { value: 'system', label: 'System', icon: <SystemThemeIcon aria-hidden="true" /> },
]

/**
 * The account panel behind the header's avatar: who is signed in, settings, theme and sign out,
 * then the workspace in use and the ways to change it.
 */
export function UserMenu({ userName, userEmail, className }: UserMenuProps) {
  const router = useRouter()
  const { theme, setTheme } = useTheme()
  const { workspaces, activeWorkspaceId, setActiveWorkspace } = useWorkspaceStore()
  const workspace = workspaces.find((item) => item.id === activeWorkspaceId)
  const name = userName || 'User'

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="bare"
          className={cn(
            'size-7 shrink-0 rounded-full border border-(--border-default) bg-(--surface-bg) transition-colors duration-150 hover:border-(--border-strong) hover:bg-(--surface-bg) active:scale-100 data-[state=open]:border-(--accent-background-strong)',
            className,
          )}
          aria-label="User menu"
          data-round=""
        >
          <Avatar name={name} size="xs" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" sideOffset={8} className="min-w-64 p-1.5 shadow-none">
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

        <DropdownMenuItem onSelect={() => router.push('/dashboard/settings')}>
          <SettingsWorkbenchIcon aria-hidden="true" />
          Settings
        </DropdownMenuItem>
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
          <ToggleGroup size="sm" aria-label="Theme" value={theme} onChange={(next) => setTheme(next)} options={THEME_OPTIONS} />
        </div>
        <DropdownMenuItem danger onSelect={() => signOut({ redirectTo: '/auth/login' })}>
          <LogoutWorkbenchIcon aria-hidden="true" />
          Sign out
        </DropdownMenuItem>

        <DropdownMenuSeparator />

        <div className="flex items-center gap-2.5 px-2 py-1.5">
          {workspace ? (
            <WorkspaceAvatar name={workspace.name} size="sm" />
          ) : (
            <div className="size-5 shrink-0 rounded-sm bg-(--border-subtle)" aria-hidden="true" />
          )}
          <div className="flex min-w-0 flex-col">
            <Text as="span" size="sm" weight="medium" truncate>
              {workspace?.name ?? 'No workspace selected'}
            </Text>
            <Text as="span" size="xs" tone="muted">
              Workspace
            </Text>
          </div>
        </div>

        <DropdownMenuSeparator />

        <DropdownMenuItem onSelect={() => router.push('/environments')}>
          <PlusWorkbenchIcon aria-hidden="true" />
          New environment
        </DropdownMenuItem>
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>
            <SwitchWorkspaceIcon aria-hidden="true" />
            Switch workspace
          </DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="min-w-48">
            {workspaces.map((item) => (
              <DropdownMenuItem key={item.id} aria-current={item.id === activeWorkspaceId ? 'true' : undefined} onSelect={() => setActiveWorkspace(item.id)}>
                <WorkspaceAvatar name={item.name} size="sm" />
                <span className="min-w-0 flex-1 truncate">{item.name}</span>
                {item.id === activeWorkspaceId && <CheckWorkbenchIcon className="text-(--accent-text)" aria-hidden="true" />}
              </DropdownMenuItem>
            ))}
          </DropdownMenuSubContent>
        </DropdownMenuSub>
        <DropdownMenuItem onSelect={() => router.push('/workspaces')}>
          <CommunityEnvIcon aria-hidden="true" />
          Manage workspaces
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
