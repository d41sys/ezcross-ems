'use client'

import { Fragment } from 'react'
import { usePathname } from 'next/navigation'
import {
  BellWorkbenchIcon,
  BoltWorkbenchIcon,
  BuildingEnvIcon,
  Button,
  CalendarWorkbenchIcon,
  CommunityEnvIcon,
  CompareRunsIcon,
  DispatchWaveIcon,
  DriversChartIcon,
  DocumentsIcon,
  EnvironmentsIcon,
  EvChargerWorkbenchIcon,
  FlameWorkbenchIcon,
  ForecastingAlgorithmsIcon,
  HeatPumpWorkbenchIcon,
  HelpWorkbenchIcon,
  HomeWorkbenchIcon,
  Link,
  LogsWorkbenchIcon,
  MonitoringWorkbenchIcon,
  NetworkViewIcon,
  OptimizationAlgorithmsIcon,
  PeakBatteryIcon,
  SidebarCloseWorkbenchIcon,
  SidebarOpenWorkbenchIcon,
  SlidingHighlight,
  SunWorkbenchIcon,
  Text,
  UsageMeterIcon,
  TransformerWorkbenchIcon,
  type WorkbenchIcon,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { useTabInView } from './environment-tabs'
import { RESOURCE_HREF } from './resource-tabs'

export interface NavItem {
  href: string
  label: string
  icon: WorkbenchIcon
  /** Only the exact path is "current"; without it every deeper path counts too. */
  exact?: boolean
  /** Other sections whose pages belong under this entry. */
  also?: string[]
}

/** The pages of the Home tab. Home has no left panel; the header names these pages to screen readers. */
export const HOME_NAV: NavItem[][] = [
  [
    { href: '/dashboard', label: 'Dashboard', icon: HomeWorkbenchIcon, exact: true },
    { href: '/dashboard/analytics-studio', label: 'Analytics Studio', icon: DriversChartIcon },
    { href: '/environments', label: 'Environments', icon: EnvironmentsIcon },
    { href: '/dashboard/portfolio', label: 'Portfolio & Reports', icon: DriversChartIcon },
    { href: '/dashboard/district-planning', label: 'District planning', icon: CommunityEnvIcon },
    { href: '/dashboard/multi-energy', label: 'Multi-energy district', icon: HeatPumpWorkbenchIcon },
  ],
  [
    { href: '/forecasting', label: 'Forecasting', icon: ForecastingAlgorithmsIcon },
    { href: '/dashboard/forecast-verification', label: 'Forecast verification', icon: ForecastingAlgorithmsIcon },
    { href: '/dashboard/conformal-calibration', label: 'Conformal Calibration', icon: ForecastingAlgorithmsIcon },
    { href: '/optimization', label: 'Optimization', icon: OptimizationAlgorithmsIcon, also: ['/experiments'] },
    { href: '/dashboard/flexibility', label: 'Flexibility', icon: DispatchWaveIcon },
    { href: '/dashboard/rolling-horizon', label: 'Rolling-horizon dispatch', icon: DispatchWaveIcon },
    { href: '/dashboard/dro-dispatch', label: 'Wasserstein DRO', icon: OptimizationAlgorithmsIcon },
    { href: '/dashboard/study-pipeline', label: 'Study pipeline', icon: CompareRunsIcon },
    { href: '/schedules', label: 'Schedules', icon: CalendarWorkbenchIcon },
    { href: '/dashboard/alerts', label: 'Alerts', icon: BellWorkbenchIcon },
    { href: '/dashboard/tariffs', label: 'Tariffs', icon: UsageMeterIcon },
    { href: '/dashboard/ev-depot', label: 'EV fleet depot', icon: EvChargerWorkbenchIcon },
    { href: '/dashboard/grid-congestion', label: 'Grid congestion', icon: TransformerWorkbenchIcon },
    { href: '/dashboard/network-flex', label: 'Network-aware ADMM & P-Q FOR', icon: NetworkViewIcon },
    { href: '/dashboard/ancillary-markets', label: 'Ancillary markets', icon: BoltWorkbenchIcon },
    { href: '/dashboard/market-compliance', label: 'Market compliance', icon: MonitoringWorkbenchIcon },
    { href: '/dashboard/asset-diagnostics', label: 'Asset diagnostics', icon: PeakBatteryIcon },
    { href: '/dashboard/clean-energy-compliance', label: 'EU Compliance', icon: DocumentsIcon },
    { href: '/dashboard/p2x-hydrogen', label: 'P2X & Hydrogen', icon: FlameWorkbenchIcon },
    { href: '/dashboard/thermal-systems', label: 'Thermal & WKO', icon: HeatPumpWorkbenchIcon },
    { href: '/dashboard/grid-code-vvo', label: 'Grid Code & VVO', icon: TransformerWorkbenchIcon },
    { href: '/dashboard/community-markets', label: 'Community Markets', icon: CommunityEnvIcon },
    { href: '/dashboard/dso-deferral', label: 'DSO Deferral & DLR', icon: TransformerWorkbenchIcon },
    { href: '/dashboard/system-adequacy', label: 'System adequacy', icon: MonitoringWorkbenchIcon },
    { href: '/dashboard/stochastic-stability', label: 'Stochastic & Stability', icon: OptimizationAlgorithmsIcon },
    { href: '/dashboard/ci-flexibility', label: 'C&I Flexibility', icon: BuildingEnvIcon },
    { href: '/dashboard/industrial-municipal', label: 'Industrial & Municipal', icon: MonitoringWorkbenchIcon },
    { href: '/dashboard/renewable-thermal-hubs', label: 'Renewable Thermal Hubs', icon: EnvironmentsIcon },
    { href: '/dashboard/transport-hubs', label: 'Transport Hubs', icon: EvChargerWorkbenchIcon },
    { href: '/dashboard/heavy-industry-offshore', label: 'Heavy Industry & Offshore', icon: TransformerWorkbenchIcon },
    { href: '/dashboard/agri-bipv-desalination', label: 'Agri, BIPV & Desalination', icon: SunWorkbenchIcon },
  ],
]

/** The pages of one environment's tab, in groups: build and run, review the runs, watch the results. */
export function environmentNav(id: number): NavItem[][] {
  const base = `/environments/${id}`
  return [
    [
      { href: base, label: 'Energy system', icon: BuildingEnvIcon, exact: true },
      { href: '/forecasting', label: 'Forecasting', icon: ForecastingAlgorithmsIcon },
      { href: '/optimization', label: 'Optimization', icon: OptimizationAlgorithmsIcon, also: ['/experiments'] },
      { href: '/dashboard/flexibility', label: 'Flexibility', icon: DispatchWaveIcon },
    ],
    [
      { href: `${base}/simulations`, label: 'Logs', icon: LogsWorkbenchIcon },
      { href: `${base}/comparison`, label: 'Comparison', icon: CompareRunsIcon, also: [`${base}/compare`] },
    ],
    [{ href: `${base}/visualization`, label: 'Monitoring', icon: MonitoringWorkbenchIcon }],
  ]
}

export function isCurrent(item: NavItem, pathname: string) {
  if (item.exact) return pathname === item.href
  return [item.href, ...(item.also ?? [])].some((href) => pathname === href || pathname.startsWith(`${href}/`))
}

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
// Names stay in the page and are clipped by the row, so the rail and the list are one layout at two widths.
const ROW = cn(
  'flex h-8 shrink-0 items-center gap-2.5 overflow-hidden rounded-[7px] border border-transparent px-2 text-xs whitespace-nowrap transition-colors duration-150 [&_svg]:size-4 [&_svg]:shrink-0',
  FOCUS,
)
const IDLE = 'text-(--text-soft) hover:text-(--text-default)'
const DIVIDER = 'my-2 border-t border-(--border-subtle)'

/**
 * The left panel of an environment's tab. It floats on the pane, so the editor's grid runs behind
 * it: a rail of icons, or a full list from `lg` up when the user opens it. Uses the same 10px
 * (`2.5`) outer inset and hairline card grammar as Home (zero drop shadows).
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
      className={cn(
        'absolute top-2.5 bottom-2.5 left-2.5 z-40 flex flex-col overflow-x-hidden overflow-y-auto rounded-xl border border-(--border-default) bg-(--surface-bg) py-2.5 shadow-none transition-[width,padding] duration-200 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
        navCollapsed
          ? 'w-[calc(var(--side-w)-0.75rem)] px-2'
          : 'w-[calc(var(--side-w)-1.25rem)] px-2.5',
      )}
    >
      <div className={cn('flex shrink-0 items-center overflow-hidden', navCollapsed ? 'flex-col gap-2' : 'gap-2')}>
        <Button
          variant="ghost"
          size="bare"
          onClick={toggleNav}
          aria-label={navCollapsed ? 'Open the left panel' : 'Close the left panel'}
          aria-expanded={!navCollapsed}
          className={cn(
            'hidden size-7 shrink-0 rounded-[7px] text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default) lg:flex [&_svg]:size-3.5',
            !navCollapsed && 'order-last ml-auto',
          )}
        >
          {navCollapsed ? <SidebarOpenWorkbenchIcon aria-hidden="true" /> : <SidebarCloseWorkbenchIcon aria-hidden="true" />}
        </Button>
        <span className="flex size-7 shrink-0 items-center justify-center rounded-[7px] bg-(--interactive-primary-bg) text-(--interactive-primary-text)">
          <EnvironmentsIcon className="size-3.5" aria-hidden="true" />
        </span>
        {!navCollapsed && (
          <div className="min-w-0 flex-1">
            <Text as="p" size="xs" weight="semibold" truncate>
              {name}
            </Text>
            <Text as="p" variant="caption" truncate>
              Environment
            </Text>
          </div>
        )}
      </div>
      <div aria-hidden="true" className={DIVIDER} />

      <nav aria-label="Environment navigation" className="relative isolate flex flex-col gap-0.5">
        <SlidingHighlight
          items="[data-slot=side-nav-item]:not([aria-current=page])"
          className="rounded-[7px] bg-(--surface-hover)"
        />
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
                  data-slot="side-nav-item"
                  aria-current={current ? 'page' : undefined}
                  className={cn(
                    ROW,
                    navCollapsed && 'justify-center px-0',
                    current
                      ? 'border-(--interactive-selected-border) bg-(--interactive-selected-bg) font-medium text-(--accent-text)'
                      : IDLE,
                  )}
                >
                  <item.icon aria-hidden="true" />
                  {!navCollapsed && <span>{item.label}</span>}
                </Link>
              )
            })}
          </Fragment>
        ))}
      </nav>

      <div className="mt-auto flex flex-col pt-2">
        <Link
          href={RESOURCE_HREF.documents}
          animation="none"
          aria-label="Open docs"
          title="Docs"
          className={cn(ROW, IDLE, 'hover:bg-(--surface-hover)', navCollapsed && 'justify-center px-0')}
        >
          <HelpWorkbenchIcon aria-hidden="true" />
          {!navCollapsed && <span>Docs</span>}
        </Link>
      </div>
    </aside>
  )
}
