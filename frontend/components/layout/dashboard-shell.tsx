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

  return (
    <div
      className={cn(
        'relative min-h-0 flex-1 px-2.5 pb-2.5 [--agent-w:0px]',
        expanded ? '[--agent-pane:clamp(420px,40vw,720px)]' : '[--agent-pane:clamp(340px,28vw,440px)]',
        isOpen && !fullView && 'lg:[--agent-w:calc(var(--agent-pane)+0.625rem)]',
      )}
    >
      {/* `--side-w` is the room the left panel takes and `--agent-w` the room the agent takes on the right: pages
          keep clear of both, the editor's canvas runs behind them. The workspace itself never changes size, so
          opening the agent does not lay out the map again. */}
      <div
        data-testid="environment-pane"
        aria-hidden={hideWorkspace || undefined}
        inert={hideWorkspace}
        className={cn(
          'relative isolate size-full overflow-hidden rounded-xl border bg-(--surface-canvas) look-grid transition-[opacity,border-color,--side-w] duration-[220ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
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
          className={cn(
            'flex size-full min-h-0 flex-col overflow-hidden focus:outline-none',
            !ownCanvas && 'pr-(--agent-w) pl-(--side-w)',
          )}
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
 * The frame of every signed-in page: the header with the tabs, then one pane that holds the page. In
 * an environment's tab the left panel floats on it, and Home has none. The AI agent floats on its
 * right and is gone when closed, or covers it in full view when launched from Home. In the
 * environment editor the grid fills the whole pane.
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
