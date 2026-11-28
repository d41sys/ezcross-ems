'use client'

import { useEffect, useRef } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { BookText, Database, Menu, Search, Sparkles } from 'lucide-react'
import {
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Kbd,
  Link,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { NotificationBell } from '@/components/notifications/notification-bell'
import { WorkspaceSwitcher } from '@/components/workspace/workspace-switcher'
import { useCommandPalette } from '@/components/command-palette'
import { EnvironmentTabs } from './environment-tabs'
import { openPanel } from './side-panels'
import { UserMenu } from './user-menu'

interface TopBarProps {
  userName?: string
  userEmail?: string
}

interface NavItem {
  href: string
  label: string
  /** Only the exact path is "current"; without it every deeper path counts too. */
  exact?: boolean
}

/** Workspace-level destinations. Settings lives in the user menu; Data and Docs are side panels. */
const MAIN_NAV: NavItem[] = [
  { href: '/dashboard', label: 'Dashboard', exact: true },
  { href: '/forecasting', label: 'Forecasting' },
  { href: '/optimization', label: 'Optimization' },
  { href: '/schedules', label: 'Schedules' },
]

function environmentNav(id: string): NavItem[] {
  const base = `/environments/${id}`
  return [
    { href: base, label: 'Energy system', exact: true },
    { href: `${base}/simulations`, label: 'Simulations' },
    { href: `${base}/visualization`, label: 'Visualization' },
    { href: `${base}/comparison`, label: 'Comparison' },
  ]
}

function isCurrent(item: NavItem, pathname: string) {
  return item.exact ? pathname === item.href : pathname === item.href || pathname.startsWith(`${item.href}/`)
}

/** 28 px controls with 8 px corners: the one control size of the top bar. */
const CONTROL = 'h-7 gap-1.5 rounded-md px-2.5 text-sm font-medium [&_svg]:size-3.5'
/** The green line under the current page sits on the bar's bottom edge, 10 px below a 28 px link in a 48 px bar. */
const NAV_LINK =
  'relative flex h-7 items-center rounded-md px-2.5 text-sm whitespace-nowrap transition-colors duration-150 hover:bg-(--surface-hover) hover:text-(--text-default) focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
const NAV_CURRENT =
  'font-medium text-(--text-default) after:absolute after:inset-x-2.5 after:-bottom-2.5 after:h-0.5 after:rounded-full after:bg-(--interactive-primary-bg)'

/**
 * The app's one bar: Home and environment tabs, navigation, search and account, 48 px tall. Inside
 * an environment the navigation switches to that environment's pages.
 */
export function TopBar({ userName, userEmail }: TopBarProps) {
  const pathname = usePathname() ?? ''
  const router = useRouter()
  const { openCommandPalette } = useCommandPalette()
  const environmentId = pathname.match(/^\/environments\/(\d+)/)?.[1]
  const items = environmentId ? environmentNav(environmentId) : MAIN_NAV
  const navLabel = environmentId ? 'Environment navigation' : 'Main navigation'
  const current = items.find((item) => isCurrent(item, pathname))

  // Screen readers get no page load on a client navigation, so the new page is announced.
  const announcerRef = useRef<HTMLDivElement | null>(null)
  const previousPathRef = useRef(pathname)
  useEffect(() => {
    if (previousPathRef.current !== pathname && announcerRef.current && current) {
      announcerRef.current.textContent = `Navigated to ${current.label}`
    }
    previousPathRef.current = pathname
  }, [pathname, current])

  return (
    <header role="banner" data-testid="dashboard-topbar" className="flex h-12 shrink-0 items-center gap-2 px-2.5">
      <div ref={announcerRef} role="status" aria-live="polite" aria-atomic="true" className="sr-only" />

      <EnvironmentTabs className="shrink" />

      {/* Below lg the links move into one menu */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="bare" className={cn(CONTROL, 'lg:hidden')} aria-label={navLabel}>
            <Menu aria-hidden="true" />
            {current?.label ?? 'Menu'}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" sideOffset={6} className="min-w-48">
          {items.map((item) => (
            <DropdownMenuItem
              key={item.href}
              aria-current={isCurrent(item, pathname) ? 'page' : undefined}
              onClick={() => router.push(item.href)}
            >
              {item.label}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      <nav aria-label={navLabel} data-testid="topbar-nav" className="hidden shrink-0 items-center gap-0.5 lg:flex">
        {items.map((item) => {
          const active = isCurrent(item, pathname)
          return (
            <Link
              key={item.href}
              href={item.href}
              animation="none"
              aria-current={active ? 'page' : undefined}
              className={cn(NAV_LINK, active ? NAV_CURRENT : 'text-(--text-soft)')}
            >
              {item.label}
            </Link>
          )
        })}
      </nav>

      {/* The label shows only when the bar has room for it, whatever the tabs and links take. */}
      <div className="@container flex min-w-13 flex-1 justify-center px-3">
        <Button
          variant="secondary"
          size="bare"
          onClick={openCommandPalette}
          aria-label="Search routes and actions"
          className="h-7 w-7 shrink-0 justify-center gap-2 rounded-md px-0 text-sm font-normal text-(--text-muted) @[11rem]:w-full @[11rem]:max-w-80 @[11rem]:justify-start @[11rem]:px-2.5 [&_svg]:size-3.5"
        >
          <Search aria-hidden="true" />
          <span className="hidden min-w-0 flex-1 truncate text-left @[11rem]:block">Search routes and actions</span>
          <Kbd className="hidden h-[18px] bg-(--surface-bg) text-2xs @[11rem]:inline-flex">⌘K</Kbd>
        </Button>
      </div>

      <div role="toolbar" aria-label="User controls" className="flex shrink-0 items-center gap-1">
        <WorkspaceSwitcher />
        <Button variant="ghost" size="bare" onClick={() => openPanel('data')} className={cn(CONTROL, 'text-(--text-default)')} aria-label="Open datasets">
          <Database aria-hidden="true" />
          <span className="hidden xl:inline">Data</span>
        </Button>
        <Button variant="ghost" size="bare" onClick={() => openPanel('docs')} className={cn(CONTROL, 'text-(--text-default)')} aria-label="Open docs">
          <BookText aria-hidden="true" />
          <span className="hidden xl:inline">Docs</span>
        </Button>
        <Button
          variant="ghost"
          size="bare"
          onClick={() => window.dispatchEvent(new Event('agent:toggle'))}
          className={cn(CONTROL, 'text-(--text-default)')}
          aria-label="Open AI agent"
        >
          <Sparkles aria-hidden="true" />
          <span className="hidden sm:inline">Agent</span>
        </Button>
        <NotificationBell />
        <UserMenu userName={userName} userEmail={userEmail} />
      </div>
    </header>
  )
}

