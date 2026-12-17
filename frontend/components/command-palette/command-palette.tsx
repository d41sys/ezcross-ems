'use client'

import { useCallback, useMemo } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import {
  Bell,
  BookOpen,
  BookText,
  Building2,
  CalendarClock,
  Database,
  Euro,
  FileText,
  Flame,
  Gauge,
  GitCompare,
  Layers,
  LayoutDashboard,
  Moon,
  Network,
  Play,
  Plus,
  Plug,
  Settings,
  ShieldCheck,
  Sun,
  TrendingUp,
  Zap,
  BarChart2,
  Activity,
  type LucideIcon,
} from '@/components/ui/solar-icons'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandFooter } from '@/components/ui'
import { useTheme } from 'next-themes'
import { RESOURCE_HREF, resourceEntry } from '@/components/layout/resource-tabs'

interface RouteItem {
  id: string
  label: string
  description: string
  href: string
  icon: LucideIcon
  category: 'navigation' | 'planning' | 'studios' | 'environment' | 'action'
}

const NAVIGATION_ROUTES: RouteItem[] = [
  { id: 'dashboard', label: 'Dashboard', description: 'Overview and quick start', href: '/dashboard', icon: LayoutDashboard, category: 'navigation' },
  { id: 'environments', label: 'Environments', description: 'Browse and open planning sites', href: '/environments', icon: Building2, category: 'navigation' },
  // Experiments is hidden from navigation for now (route stays reachable) — see frontend/TODO.md.
  { id: 'forecasting', label: 'Forecasting', description: 'Forecast tasks and runs', href: '/forecasting', icon: TrendingUp, category: 'navigation' },
  { id: 'optimization', label: 'Optimization', description: 'Optimization runs and comparisons', href: '/optimization', icon: Gauge, category: 'navigation' },
  { id: 'datasets', label: 'Datasets', description: 'Upload and manage data files', href: RESOURCE_HREF.datasets, icon: Database, category: 'navigation' },
  { id: 'schedules', label: 'Schedules', description: 'Automation and cron schedules', href: '/schedules', icon: CalendarClock, category: 'navigation' },
  { id: 'docs', label: 'Docs', description: 'Design-system guidance and EU AI Act compliance', href: RESOURCE_HREF.documents, icon: BookText, category: 'navigation' },
  { id: 'forecasting-algorithms', label: 'Forecasting algorithms', description: 'Algorithms available for forecast runs', href: RESOURCE_HREF['forecasting-algorithms'], icon: resourceEntry('forecasting-algorithms').icon, category: 'navigation' },
  { id: 'optimization-algorithms', label: 'Optimization algorithms', description: 'Algorithms available for optimization runs', href: RESOURCE_HREF['optimization-algorithms'], icon: resourceEntry('optimization-algorithms').icon, category: 'navigation' },
  { id: 'settings', label: 'Settings', description: 'Workspace and account settings', href: '/dashboard/settings', icon: Settings, category: 'navigation' },
  { id: 'workspaces', label: 'Workspaces', description: 'Manage team access', href: '/workspaces', icon: LayoutDashboard, category: 'navigation' },
  { id: 'library', label: 'Library', description: 'Datasets, simulations, and references', href: '/dashboard/library', icon: BookOpen, category: 'navigation' },
]

const PLANNING_ROUTES: RouteItem[] = [
  { id: 'tariffs', label: 'Structured Tariffs', description: 'TOU windows, CSV spot strips & EU capacity tariffs', href: '/dashboard/tariffs', icon: Euro, category: 'planning' },
  { id: 'market-prices', label: 'Day-Ahead Market Prices', description: 'European bidding-zone spot price feeds', href: '/dashboard/market-prices', icon: TrendingUp, category: 'planning' },
  { id: 'alerts', label: 'Alerts & Data Quality', description: 'Threshold alert rules and dataset quality scores', href: '/dashboard/alerts', icon: Bell, category: 'planning' },
  { id: 'portfolio', label: 'Portfolio & Study Reports', description: 'Cross-environment KPIs and HTML/PDF/Excel exports', href: '/dashboard/portfolio', icon: FileText, category: 'planning' },
  { id: 'analytics-studio', label: 'Analytics Studio', description: 'Carbon, battery wear, capacity sweeps, M&V & DR', href: '/dashboard/analytics-studio', icon: BarChart2, category: 'planning' },
  { id: 'study-pipeline', label: 'Study Pipeline', description: '6-stage reproducible district study & replay verification', href: '/dashboard/study-pipeline', icon: Activity, category: 'planning' },
  { id: 'district-planning', label: 'District Planning', description: 'Project finance bankability, resilience & LEC sharing', href: '/dashboard/district-planning', icon: Layers, category: 'planning' },
  { id: 'integrations', label: 'Integrations', description: 'Personal Access Tokens & HMAC-SHA256 webhooks', href: '/dashboard/integrations', icon: Plug, category: 'planning' },
]

const STUDIO_ROUTES: RouteItem[] = [
  { id: 'baseline-delta', label: 'Baseline-Delta & Grid Limits', description: 'Baseline vs optimized delta and curtailment limits', href: '/dashboard/baseline-delta', icon: GitCompare, category: 'studios' },
  { id: 'flexibility', label: 'Flexibility Regions & Offers', description: 'Feasible operating regions and flexibility market bids', href: '/dashboard/flexibility', icon: Zap, category: 'studios' },
  { id: 'rolling-horizon', label: 'Rolling-Horizon Dispatch', description: 'Day-ahead to real-time receding-horizon re-dispatch', href: '/dashboard/rolling-horizon', icon: Gauge, category: 'studios' },
  { id: 'forecasting-leaderboard', label: 'Forecasting Leaderboard', description: 'Champion–challenger model promotion policies', href: '/dashboard/forecasting-leaderboard', icon: TrendingUp, category: 'studios' },
  { id: 'forecast-verification', label: 'Forecast Verification & MinT', description: 'Probabilistic skill scoring and hierarchical reconciliation', href: '/dashboard/forecast-verification', icon: BarChart2, category: 'studios' },
  { id: 'conformal-calibration', label: 'Conformal Calibration', description: 'Adaptive conformal intervals and coverage diagnostics', href: '/dashboard/conformal-calibration', icon: BarChart2, category: 'studios' },
  { id: 'dro-dispatch', label: 'Wasserstein DRO Dispatch', description: 'Distributionally robust dispatch under uncertainty', href: '/dashboard/dro-dispatch', icon: Gauge, category: 'studios' },
  { id: 'network-flex', label: 'Network-Aware ADMM & P-Q FOR', description: 'Distributed ADMM and active/reactive power envelopes', href: '/dashboard/network-flex', icon: Network, category: 'studios' },
  { id: 'multi-energy', label: 'Multi-Energy District', description: 'Coupled electricity, district heat, CHP & storage', href: '/dashboard/multi-energy', icon: Flame, category: 'studios' },
  { id: 'ev-depot', label: 'EV Fleet Depot & AFIR Booster', description: 'V1G/V2G smart depot scheduling and BESS booster sizing', href: '/dashboard/ev-depot', icon: Zap, category: 'studios' },
  { id: 'grid-congestion', label: 'Grid Congestion Management', description: 'Feeder/transformer overload relief and curtailment', href: '/dashboard/grid-congestion', icon: Network, category: 'studios' },
  { id: 'ancillary-markets', label: 'Ancillary Markets & VPP', description: 'FCR, aFRR, mFRR prequalification and revenue stacking', href: '/dashboard/ancillary-markets', icon: Zap, category: 'studios' },
  { id: 'market-compliance', label: 'Market Compliance (NC DR)', description: 'Demand-response baseline audit and 15-min MTU checks', href: '/dashboard/market-compliance', icon: ShieldCheck, category: 'studios' },
  { id: 'clean-energy-compliance', label: 'EU Clean-Energy Compliance', description: 'EPBD, EU Taxonomy, RED III & GHG audit checks', href: '/dashboard/clean-energy-compliance', icon: ShieldCheck, category: 'studios' },
  { id: 'asset-diagnostics', label: 'Asset Diagnostics', description: 'PV soiling, heat-pump COP drift & BESS health', href: '/dashboard/asset-diagnostics', icon: Gauge, category: 'studios' },
  { id: 'ngsi-ld', label: 'NGSI-LD Interoperability', description: 'FIWARE NGSI-LD entity export, import & temporal queries', href: '/dashboard/ngsi-ld', icon: Plug, category: 'studios' },
  { id: 'p2x-hydrogen', label: 'P2X & Hydrogen', description: 'Electrolyzer dispatch, H2 storage & RFNBO matching', href: '/dashboard/p2x-hydrogen', icon: Flame, category: 'studios' },
  { id: 'thermal-systems', label: 'Thermal & WKO Systems', description: 'ATES/WKO aquifer storage and borehole fields', href: '/dashboard/thermal-systems', icon: Flame, category: 'studios' },
  { id: 'grid-code-vvo', label: 'Grid Code & VVO', description: 'EN 50160 voltage compliance, OLTC & Q(V)/P(V) droop', href: '/dashboard/grid-code-vvo', icon: Network, category: 'studios' },
  { id: 'community-markets', label: 'Community Markets', description: 'Peer-to-peer clearing & Shapley fair cost allocation', href: '/dashboard/community-markets', icon: Layers, category: 'studios' },
  { id: 'dso-deferral', label: 'DSO Deferral & DLR', description: 'Non-wires capex deferral & dynamic line rating', href: '/dashboard/dso-deferral', icon: Network, category: 'studios' },
  { id: 'system-adequacy', label: 'System Adequacy', description: 'Monte Carlo LOLE/EENS, ELCC & N-1 reserve margins', href: '/dashboard/system-adequacy', icon: ShieldCheck, category: 'studios' },
  { id: 'stochastic-stability', label: 'Stochastic & Stability', description: 'Multi-stage stochastic CVaR and voltage stability', href: '/dashboard/stochastic-stability', icon: Gauge, category: 'studios' },
  { id: 'ci-flexibility', label: 'C&I Flexibility', description: 'Commercial HVAC, cold-storage & shiftable loads', href: '/dashboard/ci-flexibility', icon: Building2, category: 'studios' },
  { id: 'industrial-municipal', label: 'Industrial & Municipal', description: 'Wastewater biogas, data-center UPS & batch flex', href: '/dashboard/industrial-municipal', icon: Building2, category: 'studios' },
  { id: 'renewable-thermal-hubs', label: 'Renewable Thermal Hubs', description: 'Solar-thermal pit storage, geothermal & waste heat', href: '/dashboard/renewable-thermal-hubs', icon: Flame, category: 'studios' },
  { id: 'transport-hubs', label: 'Electrified Transport Hubs', description: 'Port cold-ironing OPS, airport eGSE & rail regen ESS', href: '/dashboard/transport-hubs', icon: Zap, category: 'studios' },
  { id: 'heavy-industry-offshore', label: 'Heavy Industry & Offshore', description: 'Smelter/EAF loads, kilns & offshore hybrid parks', href: '/dashboard/heavy-industry-offshore', icon: Layers, category: 'studios' },
  { id: 'agri-bipv-desalination', label: 'Agri, BIPV & Desalination', description: 'Agrivoltaics, smart glazing BIPV & SWRO desalination', href: '/dashboard/agri-bipv-desalination', icon: Sun, category: 'studios' },
]

const ENVIRONMENT_ROUTES: Omit<RouteItem, 'href'>[] = [
  { id: 'env-energy', label: 'Energy system', description: 'Canvas editor for energy nodes', icon: Zap, category: 'environment' },
  { id: 'env-simulations', label: 'Experiments', description: 'Run and compare experiments', icon: Play, category: 'environment' },
  { id: 'env-visualization', label: 'Visualization', description: 'Charts and performance graphs', icon: BarChart2, category: 'environment' },
  { id: 'env-comparison', label: 'Comparison', description: 'Compare algorithms and runs', icon: GitCompare, category: 'environment' },
]

const ACTION_ROUTES: RouteItem[] = [
  { id: 'new-forecast', label: 'New forecast', description: 'Set up a new forecasting task', href: '/forecasting/new', icon: TrendingUp, category: 'action' },
  { id: 'new-optimization', label: 'New optimization run', description: 'Configure and run an optimization', href: '/optimization/new', icon: Gauge, category: 'action' },
  { id: 'new-schedule', label: 'New schedule', description: 'Create a recurring automation schedule', href: '/schedules', icon: CalendarClock, category: 'action' },
  { id: 'upload-dataset', label: 'Upload dataset', description: 'Import a new data file', href: RESOURCE_HREF.datasets, icon: Database, category: 'action' },
  { id: 'new-workspace', label: 'New workspace', description: 'Create a new planning workspace', href: '/workspaces', icon: Plus, category: 'action' },
]

function extractEid(pathname: string): string | undefined {
  return pathname.match(/\/environments\/(\d+)/)?.[1]
}

interface CommandPaletteProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CommandPalette({ open, onOpenChange }: CommandPaletteProps) {
  const pathname = usePathname() ?? ''
  const router = useRouter()
  // The rendered theme, not the stored preference (which may be "system").
  const { resolvedTheme: theme, setTheme } = useTheme()

  const allRoutes = useMemo((): RouteItem[] => {
    const eid = extractEid(pathname)
    const envRoutes: RouteItem[] = eid
      ? ENVIRONMENT_ROUTES.map((r) => ({
          ...r,
          href: r.id === 'env-energy' ? `/environments/${eid}` : `/environments/${eid}/${r.id.replace('env-', '')}`,
        }))
      : []
    return [...NAVIGATION_ROUTES, ...PLANNING_ROUTES, ...STUDIO_ROUTES, ...envRoutes, ...ACTION_ROUTES]
  }, [pathname])

  const toggleThemeItem = useMemo(() => ({
    id: 'toggle-theme',
    label: theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode',
    description: 'Toggle appearance',
    href: '',
    icon: theme === 'dark' ? Sun : Moon,
    category: 'action' as const,
  }), [theme])
  const grouped = useMemo(() => {
    const nav = allRoutes.filter((r) => r.category === 'navigation')
    const planning = allRoutes.filter((r) => r.category === 'planning')
    const studios = allRoutes.filter((r) => r.category === 'studios')
    const env = allRoutes.filter((r) => r.category === 'environment')
    const act = [...allRoutes.filter((r) => r.category === 'action'), toggleThemeItem]
    return [
      { label: 'Navigation', items: nav },
      { label: 'Planning & Analysis', items: planning },
      ...(env.length > 0 ? [{ label: 'Environment', items: env }] : []),
      { label: 'Actions', items: act },
      { label: 'Research Studios', items: studios },
    ]
  }, [allRoutes, toggleThemeItem])

  const handleSelect = useCallback((item: RouteItem) => {
    onOpenChange(false)
    if (item.id === 'toggle-theme') setTheme(theme === 'dark' ? 'light' : 'dark')
    else router.push(item.href)
  }, [onOpenChange, router, theme, setTheme])


  return (
    <CommandDialog open={open} onOpenChange={onOpenChange}>
      <CommandInput aria-label="Search routes and actions" placeholder="Search routes and actions…" />
      <CommandList>
        <CommandEmpty>No results found.</CommandEmpty>

        {grouped.map((group) => (
          <CommandGroup key={group.label} heading={group.label}>
            {group.items.map((item) => {
              const Icon = item.icon
              return (
                <CommandItem
                  key={item.id}
                  value={item.label}
                  icon={<Icon aria-hidden="true" />}
                  description={item.description}
                  onSelect={() => handleSelect(item)}
                >
                  {item.label}
                </CommandItem>
              )
            })}
          </CommandGroup>
        ))}

      </CommandList>
      <CommandFooter />
    </CommandDialog>
  )
}
