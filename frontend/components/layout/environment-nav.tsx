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
  ScrollText,
  SlidersHorizontal,
  TrendingUp,
  type LucideIcon,
} from 'lucide-react'
import { Link } from '@/components/ui'
import { cn } from '@/lib/utils'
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

/** The pages of the Home tab. Home has no page navigation of its own; the header names these pages to screen readers. */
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

const FOCUS = 'focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-(--focus-ring)'
// The row sits on the shell's grey, the ghost buttons' own hover wash, so an ink tint keeps hover visible.
const TAB = cn(
  'flex h-8 shrink-0 items-center gap-1.5 border-b-2 border-transparent px-2.5 text-sm whitespace-nowrap transition-colors duration-150 [&_svg]:size-4 [&_svg]:shrink-0',
  FOCUS,
)
const TAB_IDLE = 'text-(--text-soft) hover:bg-black/5 hover:text-(--text-default) dark:hover:bg-white/10'
const TAB_CURRENT = 'border-(--interactive-primary-bg) font-semibold text-(--accent-text)'
const DIVIDER = 'mx-1 h-4 shrink-0 border-l border-(--border-default)'

/**
 * The page navigation of an environment's tab: one centred row of tabs between the header and the
 * panes, the current page marked by a green line. It carries the pages an environment has (energy
 * system, forecasting, optimization, logs, comparison, monitoring) and the way to the docs; Home has
 * none. On a narrow window the labels drop out and the row scrolls inside itself.
 */
export function EnvironmentNav() {
  const pathname = usePathname() ?? ''
  const { environmentId } = useTabInView(pathname)
  if (environmentId === null) return null

  return (
    <nav
      aria-label="Environment navigation"
      data-testid="environment-nav"
      // Auto margins on the ends centre the row while it fits and let it scroll from its start when it does not.
      className="flex h-8 shrink-0 items-stretch gap-0.5 overflow-x-auto px-2.5 [&>:first-child]:ml-auto [&>:last-child]:mr-auto"
    >
      {environmentNav(environmentId).map((group, index) => (
        <Fragment key={group[0].label}>
          {index > 0 && <span aria-hidden="true" className={cn(DIVIDER, 'self-center')} />}
          {group.map((item) => {
            const current = isCurrent(item, pathname)
            return (
              <Link
                key={item.label}
                href={item.href}
                animation="none"
                title={item.label}
                aria-current={current ? 'page' : undefined}
                className={cn(TAB, current ? TAB_CURRENT : TAB_IDLE)}
              >
                <item.icon aria-hidden="true" />
                <span className="max-md:sr-only">{item.label}</span>
              </Link>
            )
          })}
        </Fragment>
      ))}
      <span aria-hidden="true" className={cn(DIVIDER, 'self-center')} />
      <Link href={RESOURCE_HREF.documents} animation="none" aria-label="Open docs" title="Docs" className={cn(TAB, TAB_IDLE)}>
        <CircleHelp aria-hidden="true" />
      </Link>
    </nav>
  )
}
