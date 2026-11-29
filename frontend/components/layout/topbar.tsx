'use client'

import { useEffect, useRef } from 'react'
import { usePathname } from 'next/navigation'
import { BookText, Database, Search, Sparkles } from 'lucide-react'
import { Button } from '@/components/ui'
import { NotificationBell } from '@/components/notifications/notification-bell'
import { useCommandPalette } from '@/components/command-palette'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { EnvironmentTabs, useTabInView } from './environment-tabs'
import { environmentNav, HOME_NAV, isCurrent } from './side-nav'
import { openPanel } from './side-panels'
import { UserMenu } from './user-menu'

interface TopBarProps {
  userName?: string
  userEmail?: string
}

/** 28 px icon controls with 8 px corners. */
const CONTROL = 'size-7 rounded-md text-(--text-default) [&_svg]:size-3.5'

/**
 * The app's header, 36 px tall: the account on the left, then the tabs (Home and one per open
 * environment), and search, datasets, docs, notifications and the AI agent on the right. While the
 * editor shows its tools strip, the AI agent button is in that strip and hidden here.
 */
export function TopBar({ userName, userEmail }: TopBarProps) {
  const pathname = usePathname() ?? ''
  const { openCommandPalette } = useCommandPalette()
  const { environmentId } = useTabInView(pathname)
  const page = (environmentId === null ? HOME_NAV : environmentNav(environmentId)).flat().find((item) => isCurrent(item, pathname))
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
    // The shell is --surface-100, the ghost buttons' own hover wash; an ink tint keeps hover visible on it.
    <header
      role="banner"
      data-testid="dashboard-topbar"
      className="flex h-9 shrink-0 items-center gap-2 px-2.5 [--interactive-ghost-hover:rgb(0_0_0/0.05)] dark:[--interactive-ghost-hover:rgb(255_255_255/0.1)]"
    >
      <div ref={announcerRef} role="status" aria-live="polite" aria-atomic="true" className="sr-only" />

      <UserMenu userName={userName} userEmail={userEmail} />
      <EnvironmentTabs />

      <div role="toolbar" aria-label="User controls" className="flex shrink-0 items-center gap-1">
        <Button variant="ghost" size="bare" onClick={openCommandPalette} className={CONTROL} aria-label="Search routes and actions" title="Search (⌘K)">
          <Search aria-hidden="true" />
        </Button>
        {/* Below `md` the header keeps its room for the tabs; Datasets and Docs stay in search (⌘K). */}
        <Button variant="ghost" size="bare" onClick={() => openPanel('data')} className={`${CONTROL} max-md:hidden`} aria-label="Open datasets" title="Datasets">
          <Database aria-hidden="true" />
        </Button>
        <Button variant="ghost" size="bare" onClick={() => openPanel('docs')} className={`${CONTROL} max-md:hidden`} aria-label="Open docs" title="Docs">
          <BookText aria-hidden="true" />
        </Button>
        <NotificationBell />
        <Button
          variant="ghost"
          size="bare"
          onClick={() => window.dispatchEvent(new Event('agent:toggle'))}
          className={cn(
            CONTROL,
            '[body:has([data-slot=editor-tools])_&]:hidden',
            agentOpen && 'bg-(--interactive-primary-bg) text-(--interactive-primary-text) hover:bg-(--interactive-primary-bg)',
          )}
          aria-label="Open AI agent"
          aria-pressed={agentOpen}
          title="AI agent"
        >
          <Sparkles aria-hidden="true" />
        </Button>
      </div>
    </header>
  )
}
