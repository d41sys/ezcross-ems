'use client'

import { Fragment } from 'react'
import { usePathname } from 'next/navigation'
import {
  Activity,
  Boxes,
  Building2,
  CalendarClock,
  CircleHelp,
  GitCompareArrows,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  ScrollText,
  SlidersHorizontal,
  TrendingUp,
  type LucideIcon,
} from 'lucide-react'
import { Button, Link, Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { useTabInView } from './environment-tabs'
import { RESOURCE_HREF } from './resource-tabs'

export interface NavItem {
  href: string
  label: string
  icon: LucideIcon
  /** Only the exact path is "current"; without it every deeper path counts too. */
  exact?: boolean
  /** Other sections whose pages belong under this entry. */
  also?: string[]
}

/** The pages of the Home tab. Home has no left panel; the header names these pages to screen readers. */
export const HOME_NAV: NavItem[][] = [
  [
    { href: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
    { href: '/environments', label: 'Environments', icon: Boxes },
  ],
  [
    { href: '/forecasting', label: 'Forecasting', icon: TrendingUp },
    { href: '/optimization', label: 'Optimization', icon: SlidersHorizontal, also: ['/experiments'] },
    { href: '/schedules', label: 'Schedules', icon: CalendarClock },
  ],
]

/** The pages of one environment's tab, in groups: build and run, review the runs, watch the results. */
export function environmentNav(id: number): NavItem[][] {
  const base = `/environments/${id}`
  return [
    [
      { href: base, label: 'Energy system', icon: Building2, exact: true },
      { href: '/forecasting', label: 'Forecasting', icon: TrendingUp },
      { href: '/optimization', label: 'Optimization', icon: SlidersHorizontal, also: ['/experiments'] },
    ],
    [
      { href: `${base}/simulations`, label: 'Logs', icon: ScrollText },
      { href: `${base}/comparison`, label: 'Comparison', icon: GitCompareArrows, also: [`${base}/compare`] },
    ],
    [{ href: `${base}/visualization`, label: 'Monitoring', icon: Activity }],
  ]
}

export function isCurrent(item: NavItem, pathname: string) {
  if (item.exact) return pathname === item.href
  return [item.href, ...(item.also ?? [])].some((href) => pathname === href || pathname.startsWith(`${href}/`))
}

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
// Names stay in the page and are clipped by the row, so the rail and the list are one layout at two widths.
const ROW = cn('flex h-8 shrink-0 items-center gap-2.5 overflow-hidden rounded-md px-2 text-sm whitespace-nowrap transition-colors duration-150 [&_svg]:size-4 [&_svg]:shrink-0', FOCUS)
const IDLE = 'text-(--text-soft) hover:bg-(--surface-hover) hover:text-(--text-default)'
const DIVIDER = 'my-2 border-t border-(--border-default)'

/**
 * The left panel of an environment's tab. It floats on the pane, so the editor's grid runs behind
 * it: a 56 px rail of icons, or a 240 px list from `lg` up when the user opens it. Its width follows
 * the pane's `--side-w`, so it eases together with everything placed beside it. Home has no panel.
 */
export function SideNav() {
  const pathname = usePathname() ?? ''
  const { navCollapsed, toggleNav } = useEnvironmentTabsStore()
  const { tabs, environmentId } = useTabInView(pathname)
  if (environmentId === null) return null
  const name = tabs.find((tab) => tab.id === environmentId)?.name ?? `Environment ${environmentId}`

  return (
    <aside
      data-testid="side-nav"
      // 8 px: the pane's 12 px corner less the 4 px this panel is inset from it, so the two corners are concentric.
      className="absolute top-1 bottom-1 left-1 z-40 flex w-[calc(var(--side-w)-0.5rem)] flex-col overflow-x-hidden overflow-y-auto rounded-md bg-(--surface-bg) px-3 py-2 shadow-float"
    >
      <div className="flex shrink-0">
        <Button
          variant="ghost"
          size="bare"
          onClick={toggleNav}
          aria-label={navCollapsed ? 'Open the left panel' : 'Close the left panel'}
          aria-expanded={!navCollapsed}
          className="ml-auto hidden size-8 shrink-0 rounded-md text-(--text-soft) lg:flex [&_svg]:size-4"
        >
          {navCollapsed ? <PanelLeftOpen aria-hidden="true" /> : <PanelLeftClose aria-hidden="true" />}
        </Button>
      </div>

      <div className="mt-1 flex shrink-0 items-center gap-2.5 overflow-hidden lg:mt-2">
        <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-(--interactive-primary-bg) text-(--interactive-primary-text)">
          <Boxes className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <Text as="p" size="sm" weight="semibold" truncate>
            {name}
          </Text>
          <Text as="p" size="xs" tone="muted" truncate>
            Environment
          </Text>
        </div>
      </div>
      <div aria-hidden="true" className={DIVIDER} />

      <nav aria-label="Environment navigation" className="flex flex-col gap-0.5">
        {environmentNav(environmentId).map((group, index) => (
          <Fragment key={group[0].label}>
            {index > 0 && <div aria-hidden="true" className={DIVIDER} />}
            {group.map((item) => {
              const current = isCurrent(item, pathname)
              return (
                <Link
                  key={item.label}
                  href={item.href}
                  animation="none"
                  title={item.label}
                  aria-current={current ? 'page' : undefined}
                  className={cn(
                    ROW,
                    current
                      ? 'border border-(--interactive-selected-border) bg-(--interactive-selected-bg) font-semibold text-(--accent-text)'
                      : IDLE,
                  )}
                >
                  <item.icon aria-hidden="true" />
                  <span>{item.label}</span>
                </Link>
              )
            })}
          </Fragment>
        ))}
      </nav>

      <div className="mt-auto flex flex-col pt-2">
        <Link href={RESOURCE_HREF.documents} animation="none" aria-label="Open docs" title="Docs" className={cn(ROW, IDLE)}>
          <CircleHelp aria-hidden="true" />
          <span>Docs</span>
        </Link>
      </div>
    </aside>
  )
}
