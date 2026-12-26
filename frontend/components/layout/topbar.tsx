'use client'

import { useEffect, useRef } from 'react'
import { usePathname } from 'next/navigation'
import { AgentWorkbenchIcon, Button, Kbd, SearchWorkbenchIcon } from '@/components/ui'
import { NotificationBell } from '@/components/notifications/notification-bell'
import { useCommandPalette } from '@/components/command-palette'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { DigiresLogo } from './digires-logo'
import { EnvironmentTabs, useTabInView } from './environment-tabs'
import { environmentNav, HOME_NAV, isCurrent } from './side-nav'
import { resourceEntry } from './resource-tabs'
import { UserMenu } from './user-menu'

interface TopBarProps {
  userName?: string
  userEmail?: string
}

/**
 * The app's header, 40 px tall: brand emblem and tabs on the left (Home, open environments and
 * resources, and the tab launcher), and the command search bar, notifications, AI agent toggle,
 * and account avatar on the right. While the editor shows its tools strip, the AI agent button
 * lives in that strip and hides here.
 */
export function TopBar({ userName, userEmail }: TopBarProps) {
  const pathname = usePathname() ?? ''
  const { openCommandPalette } = useCommandPalette()
  const { environmentId, resourceId } = useTabInView(pathname)
  const page = resourceId
    ? resourceEntry(resourceId)
    : (environmentId === null ? HOME_NAV : environmentNav(environmentId)).flat().find((item) => isCurrent(item, pathname))
  const agentOpen = useEnvironmentTabsStore((state) => state.agentOpen)

  // Screen readers get no page load on a client navigation, so the new page is announced.
  const announcerRef = useRef<HTMLDivElement | null>(null)
  const previousPathRef = useRef(pathname)
  useEffect(() => {
    if (previousPathRef.current !== pathname && announcerRef.current && page) {
      announcerRef.current.textContent = `Navigated to ${page.label}`
    }
    previousPathRef.current = pathname
  }, [pathname, page])

  return (
    // The shell is --surface-100; hairline surface controls lift cleanly off the rail without shadows.
    <header
      role="banner"
      data-testid="dashboard-topbar"
      className="flex h-10 shrink-0 items-center gap-2 px-2.5 [--interactive-ghost-hover:rgb(0_0_0/0.05)] dark:[--interactive-ghost-hover:rgb(255_255_255/0.08)]"
    >
      <div ref={announcerRef} role="status" aria-live="polite" aria-atomic="true" className="sr-only" />

      {/* Authentic DigiRES brand mark anchoring the workbench titlebar */}
      <div className="flex shrink-0 items-center gap-2" aria-hidden="true">
        <DigiresLogo variant="mark" size={18} label={null} />
        <span className="h-3.5 w-px bg-(--border-default)" />
      </div>

      <EnvironmentTabs />

      <div role="toolbar" aria-label="User controls" className="flex shrink-0 items-center gap-1.5">
        <Button
          variant="bare"
          size="bare"
          onClick={openCommandPalette}
          className="inline-flex h-7 items-center gap-2 rounded-sm border border-(--border-default) bg-(--surface-bg) pl-2 pr-2 sm:pr-[3px] text-xs font-normal text-(--text-muted) transition-[color,background-color,border-color,scale] duration-150 active:scale-[0.96] motion-reduce:active:scale-100 hover:border-(--border-strong) hover:text-(--text-default)"
          aria-label="Search routes and actions"
          title="Search (⌘K)"
        >
          <SearchWorkbenchIcon className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="hidden md:inline">Search…</span>
          <Kbd className="hidden rounded-[3px] sm:inline-flex">⌘K</Kbd>
        </Button>

        <NotificationBell />

        <Button
          variant="bare"
          size="bare"
          onClick={() => window.dispatchEvent(new Event('agent:toggle'))}
          className={cn(
            'inline-flex h-7 items-center gap-1.5 rounded-sm border px-2.5 text-xs font-medium transition-[color,background-color,border-color,scale] duration-150 active:scale-[0.96] motion-reduce:active:scale-100',
            '[body:has([data-slot=editor-tools])_&]:hidden',
            agentOpen
              ? 'border-(--interactive-primary-bg) bg-(--interactive-primary-bg) text-(--interactive-primary-text)'
              : 'border-(--border-default) bg-(--surface-bg) text-(--text-default) hover:border-(--border-strong)',
          )}
          aria-label="Open AI agent"
          aria-pressed={agentOpen}
          title="AI agent"
        >
          <AgentWorkbenchIcon className={cn('size-3.5 shrink-0', !agentOpen && 'text-(--accent-text)')} aria-hidden="true" />
          <span className="hidden sm:inline">Agent</span>
        </Button>

        <span aria-hidden="true" className="mx-0.5 h-4 w-px bg-(--border-default)" />
        <UserMenu userName={userName} userEmail={userEmail} />
      </div>
    </header>
  )
}
