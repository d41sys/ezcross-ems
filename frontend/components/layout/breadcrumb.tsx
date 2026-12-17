'use client'

import { usePathname } from 'next/navigation'
import { ChevronRight } from '@/components/ui/solar-icons'
import { Badge, Link, Text, SlidingHighlight } from '@/components/ui'
import { cn } from '@/lib/utils'
import { useHeaderState } from './header-state'

const SEGMENT_LABELS: Record<string, string> = {
  dashboard: 'Dashboard',
  'baseline-delta': 'Baseline-Delta & Grid Limits',
  'analytics-studio': 'Analytics Studio',
  alerts: 'Alerts',
  activity: 'Activity',
  environments: 'Environments',
  projects: 'Projects',
  settings: 'Settings',
  integrations: 'Integrations',
  library: 'Library',
  'market-prices': 'Market prices',
  models: 'Model comparison',
  compare: 'Compare',
  results: 'Results',
  experiments: 'Experiments',
  new: 'New',
  forecasting: 'Forecasting',
  flexibility: 'Flexibility',
  'forecasting-leaderboard': 'Forecasting leaderboard',
  'forecast-verification': 'Forecast verification',
  optimization: 'Optimization',
  schedules: 'Schedules',
  visualization: 'Visualization',
  comparison: 'Comparison',
  simulations: 'Experiments',
  buildings: 'Building info',
  workspaces: 'Workspaces',
  portfolio: 'Portfolio & Reports',
  files: 'Files & data',
  lec: 'Energy community',
  'ngsi-ld': 'NGSI-LD Interop',
  tariffs: 'Tariffs',
  'district-planning': 'District planning',
  'rolling-horizon': 'Rolling-horizon dispatch',
  'multi-energy': 'Multi-energy district',
  'ev-depot': 'EV fleet depot',
  'grid-congestion': 'Grid congestion',
  'dro-dispatch': 'Wasserstein DRO dispatch',
  'network-flex': 'Network-aware ADMM & P-Q FOR',
  'study-pipeline': 'Study pipeline',
  'ancillary-markets': 'Ancillary markets',
  'market-compliance': 'Market compliance',
  'asset-diagnostics': 'Asset diagnostics',
  'clean-energy-compliance': 'Clean-energy compliance',
  'p2x-hydrogen': 'P2X & Hydrogen',
  'thermal-systems': 'Thermal & WKO',
  'grid-code-vvo': 'Grid Code & VVO',
  'community-markets': 'Community Markets',
  'dso-deferral': 'DSO Deferral & DLR',
  'conformal-calibration': 'Conformal Calibration',
  'system-adequacy': 'System Adequacy',
  'stochastic-stability': 'Stochastic & Stability',
  'ci-flexibility': 'C&I Flexibility',
  'industrial-municipal': 'Industrial & Municipal',
  'renewable-thermal-hubs': 'Renewable Thermal Hubs',
  'transport-hubs': 'Transport Hubs',
  'heavy-industry-offshore': 'Heavy Industry & Offshore',
  'agri-bipv-desalination': 'Agri, BIPV & Desalination',
}

/** Labels that depend on the section: `<section>/<segment>` → label. */
const SECTION_LABELS: Record<string, string> = {
  'forecasting/new': 'New forecast',
  'optimization/new': 'New run',
  'optimization/compare': 'Compare runs',
  'experiments/compare': 'Compare experiments',
  'workspaces/new': 'New workspace',
}

/** Grouping segments with no page of their own: skipped, and they name the id that follows. */
const ID_PREFIX: Record<string, string> = { runs: 'Run', run: 'Run', result: 'Run' }

interface Crumb {
  label: string
  href: string
  isId: boolean
}

function idLabel(section: string, prev: string | undefined, id: string): string {
  if (prev && ID_PREFIX[prev]) {
    // Optimization run pages are the run's results page.
    return section === 'optimization' ? 'Results' : `${ID_PREFIX[prev]} #${id}`
  }
  if (section === 'forecasting') return `Task #${id}`
  return `#${id}`
}

function buildCrumbs(pathname: string): Crumb[] {
  const segments = pathname.split('/').filter(Boolean)
  const section = segments[0] ?? ''
  const crumbs: Crumb[] = []
  let path = ''

  segments.forEach((seg, i) => {
    path += `/${seg}`
    const isId = /^\d+$/.test(seg)
    if (!isId && ID_PREFIX[seg] && i < segments.length - 1) return
    const label = isId
      ? idLabel(section, segments[i - 1], seg)
      : (SECTION_LABELS[`${segments[i - 1] ?? ''}/${seg}`] ?? SEGMENT_LABELS[seg] ?? seg)
    // `isId` drives the mono figure style, so only labels that show the number keep it.
    crumbs.push({ label, href: path, isId: isId && label.includes('#') })
  })

  return crumbs
}

export interface BreadcrumbProps {
  className?: string
  variant?: 'topbar' | 'standalone'
}

export function Breadcrumb({ className, variant = 'standalone' }: BreadcrumbProps) {
  const pathname = usePathname() ?? ''
  const crumbs = buildCrumbs(pathname)
  const { title, parentTitle, meta } = useHeaderState()

  // In standalone mode, don't render on root or single-segment paths
  if (variant === 'standalone' && crumbs.length <= 1) return null

  if (variant === 'topbar') {
    return (
      <nav aria-label="Breadcrumb" className={cn('relative isolate flex min-w-0 items-center gap-0.5', className)}>
        <SlidingHighlight items="a[href]" className="rounded-md bg-(--surface-hover)" />
        {crumbs.map((crumb, i) => {
          const isLast = i === crumbs.length - 1
          const nextCrumb = crumbs[i + 1]
          const isEnvironmentCrumb = /^\d+$/.test(crumb.href.split('/').filter(Boolean).at(-1) ?? '')
          const label = isLast && title
            ? title
            : isEnvironmentCrumb && nextCrumb && parentTitle
              ? parentTitle
              : crumb.label
          const numeric = crumb.isId && label === crumb.label

          return (
            // Middle crumbs give way first; the section root and the current page stay readable.
            <span
              key={crumb.href}
              className={cn(
                'flex min-w-0 items-center gap-0.5',
                i === 0 && 'shrink-0',
                isLast && i > 0 && 'max-w-80 shrink-0',
              )}
            >
              {i > 0 && (
                <ChevronRight
                  size={12}
                  strokeWidth={2}
                  className="shrink-0 text-(--text-muted)"
                  aria-hidden="true"
                />
              )}
              {isLast ? (
                <Text
                  as="span"
                  className={cn(
                    'truncate px-1.5 text-base font-semibold text-(--text-default)',
                    i === 0 && '-ml-1.5',
                    numeric && 'text-numeric',
                  )}
                  aria-current="page"
                >
                  {label}
                </Text>
              ) : (
                <Link
                  href={crumb.href}
                  animation="none"
                  className={cn(
                    'truncate rounded-md px-1.5 py-1 text-base font-light text-(--text-muted) transition-colors hover:text-(--text-default)',
                    i === 0 && '-ml-1.5',
                    numeric && 'text-numeric',
                  )}
                >
                  {label}
                </Link>
              )}
              {isLast && meta && (
                <Badge status={meta.toLowerCase()} size="sm" className="ml-1 shrink-0">
                  {meta}
                </Badge>
              )}
            </span>
          )
        })}
      </nav>
    )
  }

  return (
    <nav
      aria-label="Breadcrumb"
      className={cn(
        'flex items-center gap-1 border-b border-(--border-subtle) bg-(--surface-bg) px-6 py-2 text-sm text-(--text-muted)',
        className,
      )}
    >
      <ol role="list" className="flex min-w-0 items-center gap-1">
        {crumbs.map((crumb, i) => {
          const isLast = i === crumbs.length - 1
          return (
            <li key={crumb.href} className="flex min-w-0 items-center gap-1">
              {i > 0 && (
                <ChevronRight
                  size={11}
                  strokeWidth={2}
                  className="shrink-0 text-(--text-muted)"
                  aria-hidden="true"
                />
              )}
              {isLast ? (
                <Text
                  as="span"
                  className={cn('truncate font-medium text-(--text-default)', crumb.isId && 'text-numeric')}
                  aria-current="page"
                >
                  {crumb.label}
                </Text>
              ) : (
                <Link
                  href={crumb.href}
                  className={cn(
                    'truncate rounded-sm transition-colors hover:text-(--text-default) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                    crumb.isId && 'text-numeric',
                  )}
                >
                  {crumb.label}
                </Link>
              )}
            </li>
          )
        })}
      </ol>
    </nav>
  )
}
