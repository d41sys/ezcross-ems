'use client'

import { useEffect } from 'react'
import { usePathname } from 'next/navigation'
import { Link, PageScrollArea } from '@/components/ui'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { Breadcrumb } from './breadcrumb'
import { useTabInView } from './environment-tabs'
import { SideNav } from './side-nav'
import { TopBar } from './topbar'
import { HeaderStateProvider } from './header-state'
import { AgentProvider, useAgent } from '../agent/agent-provider'
import { AgentDrawer } from '../agent/agent-drawer'

interface DashboardShellProps {
  children: React.ReactNode
  userName: string
  userEmail: string
}

/** Remembers whether the AI agent pane was open: reopens it once the stored state is read, then records every change. */
function AgentPaneMemory() {
  const { isOpen, open } = useAgent()
  useEffect(() => {
    const restore = () => {
      if (useEnvironmentTabsStore.getState().agentOpen) open()
    }
    if (useEnvironmentTabsStore.persist.hasHydrated()) restore()
    return useEnvironmentTabsStore.persist.onFinishHydration(restore)
  }, [open])
  useEffect(() => {
    // Before the stored state is read, "closed" is only the starting value and must not overwrite it.
    if (useEnvironmentTabsStore.persist.hasHydrated()) useEnvironmentTabsStore.getState().setAgentOpen(isOpen)
  }, [isOpen])
  return null
}

/**
 * The frame of every signed-in page: the header with the tabs, then two panes side by side. The
 * first pane holds the page; in an environment's tab the left panel floats on it, and Home has
 * none. The AI agent pane sits to its right and is gone when closed. In the environment editor the
 * grid fills the whole pane.
 */
export function DashboardShell({ children, userName, userEmail }: DashboardShellProps) {
  const pathname = usePathname() ?? ''
  const navCollapsed = useEnvironmentTabsStore((state) => state.navCollapsed)
  const { environmentId, resourceId } = useTabInView(pathname)
  const inEnvironment = environmentId !== null
  const ownCanvas = /^\/environments\/\d+$/.test(pathname)
  // Inside an environment the left panel already names the page, and a resource's tab names its own.
  const nested = pathname.split('/').filter(Boolean).length > 1 && !pathname.startsWith('/environments/') && resourceId === null

  return (
    <AgentProvider>
      <AgentPaneMemory />
      <HeaderStateProvider>
        {/* The header and the gutters around the panes take the rail grey (owner, #274); the panes keep their hairline. */}
        <div data-testid="dashboard-product-shell" className="flex h-screen flex-col overflow-hidden bg-(--surface-100)">
          <Link
            href="#main-content"
            className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-(--interactive-primary-bg) focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-(--interactive-primary-text) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Skip to main content
          </Link>

          <TopBar userName={userName} userEmail={userEmail} />

          <div className="flex min-h-0 flex-1 gap-1.5 px-2.5 pb-2.5">
            {/* `--side-w` is the room the left panel takes: pages start after it, the editor's grid runs behind it.
                It is a registered length (globals.css), so the panel and everything beside it ease as one. */}
            <div
              data-testid="environment-pane"
              className={cn(
                'relative isolate min-w-0 flex-1 overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-canvas) transition-[--side-w] duration-200 ease-(--ease-out-soft) motion-reduce:transition-none',
                inEnvironment ? '[--side-w:4rem]' : '[--side-w:0px]',
                inEnvironment && !navCollapsed && 'lg:[--side-w:15.5rem]',
              )}
            >
              <SideNav />
              <main
                id="main-content"
                tabIndex={-1}
                aria-label="Dashboard content"
                data-testid="dashboard-content-frame"
                className={cn('flex size-full min-h-0 flex-col overflow-hidden focus:outline-none', !ownCanvas && 'pl-(--side-w)')}
              >
                {/* A page with its own back link already names its parent; the trail would say it twice. */}
                {!ownCanvas && nested && (
                  <Breadcrumb variant="topbar" className="shrink-0 px-8 pt-4 [main:has([data-slot=page-header][data-back])_&]:hidden" />
                )}
                <PageScrollArea key={pathname}>{children}</PageScrollArea>
              </main>
            </div>
            <AgentDrawer />
          </div>
        </div>
      </HeaderStateProvider>
    </AgentProvider>
  )
}
