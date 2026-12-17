'use client'

import { useCallback, useEffect, useState } from 'react'
import { usePathname } from 'next/navigation'
import { Link, PageScrollArea } from '@/components/ui'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { AppOpeningIntro } from './app-opening-intro'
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

function WorkspaceFrames({
  children,
  inEnvironment,
  navCollapsed,
  ownCanvas,
  nested,
  pathname,
}: {
  children: React.ReactNode
  inEnvironment: boolean
  navCollapsed: boolean
  ownCanvas: boolean
  nested: boolean
  pathname: string
}) {
  const { isOpen, fullView, expanded } = useAgent()
  const hideWorkspace = isOpen && fullView
  const desktopColumns = !isOpen
    ? 'lg:grid-cols-[100fr_0fr]'
    : fullView
      ? 'lg:grid-cols-[0fr_100fr]'
      : expanded
        ? 'lg:grid-cols-[60fr_40fr]'
        : 'lg:grid-cols-[70fr_30fr] xl:grid-cols-[74fr_26fr]'

  return (
    <div
      className={cn(
        'grid min-h-0 flex-1 grid-cols-[1fr] px-2.5 pb-2.5 transition-[grid-template-columns,gap] duration-[300ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
        desktopColumns,
        isOpen && !fullView ? 'lg:gap-1.5' : 'gap-0',
      )}
    >
      {/* `--side-w` is the room the left panel takes: pages start after it, the editor's grid runs behind it.
          On desktop, the workspace and Agent pane share a 2-track CSS Grid so open/close and Full View glide in lockstep. */}
      <div
        data-testid="environment-pane"
        aria-hidden={hideWorkspace || undefined}
        inert={hideWorkspace}
        className={cn(
          'relative isolate min-h-0 min-w-0 overflow-hidden rounded-xl border bg-(--surface-canvas) look-grid transition-[opacity,border-color,--side-w] duration-[220ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
          hideWorkspace
            ? 'pointer-events-none border-transparent opacity-0'
            : 'border-(--border-default) opacity-100',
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
            <Breadcrumb variant="topbar" className="shrink-0 px-3 pt-2.5 [main:has([data-slot=page-header][data-back])_&]:hidden" />
          )}
          <PageScrollArea key={pathname}>{children}</PageScrollArea>
        </main>
      </div>
      <AgentDrawer />
    </div>
  )
}

/**
 * The frame of every signed-in page: the header with the tabs, then two panes side by side. The
 * first pane holds the page; in an environment's tab the left panel floats on it, and Home has
 * none. The AI agent pane sits to its right and is gone when closed, or expands to full view when
 * launched from Home. In the environment editor the grid fills the whole pane.
 */
export function DashboardShell({ children, userName, userEmail }: DashboardShellProps) {
  const pathname = usePathname() ?? ''
  const navCollapsed = useEnvironmentTabsStore((state) => state.navCollapsed)
  const { environmentId, resourceId } = useTabInView(pathname)
  const inEnvironment = environmentId !== null
  const ownCanvas = /^\/environments\/\d+$/.test(pathname)
  // Inside an environment the left panel already names the page, a resource's tab names its own,
  // and top-level /dashboard/<workbench> pages sit flush at p-2.5 like /forecasting and /optimization.
  const segments = pathname.split('/').filter(Boolean)
  const isTopLevelDashboardRoute = segments.length === 2 && segments[0] === 'dashboard'
  const nested =
    segments.length > 1 &&
    !pathname.startsWith('/environments/') &&
    !isTopLevelDashboardRoute &&
    resourceId === null
  const [introActive, setIntroActive] = useState(false)
  const handleIntroActive = useCallback((active: boolean) => setIntroActive(active), [])

  return (
    <AgentProvider>
      <AgentPaneMemory />
      <HeaderStateProvider>
        {/* The header and the gutters around the panes take the rail grey (owner, #274); the panes keep their hairline. */}
        <div data-testid="dashboard-product-shell" className="relative flex h-screen flex-col overflow-hidden bg-(--surface-100)">
          <AppOpeningIntro onActiveChange={handleIntroActive} />
          <Link
            href="#main-content"
            onClick={() => {
              document.getElementById('main-content')?.focus()
            }}
            className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-(--interactive-primary-bg) focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-(--interactive-primary-text) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Skip to main content
          </Link>

          <div
            className={cn(
              'flex min-h-0 flex-1 flex-col transition-[transform,opacity] duration-[360ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
              introActive ? 'scale-[0.992] opacity-80' : 'scale-100 opacity-100',
            )}
          >
            <TopBar userName={userName} userEmail={userEmail} />

            <WorkspaceFrames
              inEnvironment={inEnvironment}
              navCollapsed={navCollapsed}
              ownCanvas={ownCanvas}
              nested={nested}
              pathname={pathname}
            >
              {children}
            </WorkspaceFrames>
          </div>
        </div>
      </HeaderStateProvider>
    </AgentProvider>
  )
}
