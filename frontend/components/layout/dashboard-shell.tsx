'use client'

import { usePathname } from 'next/navigation'
import { Link, PageScrollArea } from '@/components/ui'
import { cn } from '@/lib/utils'
import { Breadcrumb } from './breadcrumb'
import { SidePanels } from './side-panels'
import { TopBar } from './topbar'
import { HeaderStateProvider } from './header-state'
import { AgentProvider } from '../agent/agent-provider'
import { AgentDrawer } from '../agent/agent-drawer'

interface DashboardShellProps {
  children: React.ReactNode
  userName: string
  userEmail: string
}

/**
 * The frame of every signed-in page: one top bar, then the page inside a bordered canvas.
 * The environment editor draws its own bar and canvas, so it gets the bare page.
 */
export function DashboardShell({ children, userName, userEmail }: DashboardShellProps) {
  const pathname = usePathname() ?? ''
  const ownChrome = /^\/environments\/\d+$/.test(pathname)
  // Inside an environment the bar already carries that environment's pages.
  const nested = pathname.split('/').filter(Boolean).length > 1 && !pathname.startsWith('/environments/')

  return (
    <AgentProvider>
      <HeaderStateProvider>
        <div data-testid="dashboard-product-shell" className="flex h-screen flex-col overflow-hidden bg-(--surface-bg)">
          <Link
            href="#main-content"
            className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-(--interactive-primary-bg) focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-(--interactive-primary-text) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Skip to main content
          </Link>

          {!ownChrome && <TopBar userName={userName} userEmail={userEmail} />}

          <main
            id="main-content"
            tabIndex={-1}
            aria-label="Dashboard content"
            data-testid="dashboard-content-frame"
            className={cn(
              'flex min-h-0 flex-1 flex-col overflow-hidden focus:outline-none',
              !ownChrome && 'mx-2.5 mb-2.5 rounded-xl border border-(--border-default) bg-(--surface-canvas)',
            )}
          >
            {/* A page with its own back link already names its parent; the trail would say it twice. */}
            {!ownChrome && nested && (
              <Breadcrumb variant="topbar" className="shrink-0 px-8 pt-4 [main:has([data-slot=page-header][data-back])_&]:hidden" />
            )}
            <PageScrollArea key={pathname}>{children}</PageScrollArea>
          </main>
        </div>
        <AgentDrawer />
        <SidePanels />
      </HeaderStateProvider>
    </AgentProvider>
  )
}
