'use client'

import { useCallback, useMemo } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import {
  LayoutDashboard,
  TrendingUp,
  Gauge,
  Database,
  CalendarClock,
  BookText,
  Settings,
  Zap,
  Building2,
  Play,
  BarChart2,
  GitCompare,
  Plus,
  BookOpen,
  Moon,
  Sun,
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
  category: 'navigation' | 'environment' | 'action'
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
    return [...NAVIGATION_ROUTES, ...envRoutes, ...ACTION_ROUTES]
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
    const env = allRoutes.filter((r) => r.category === 'environment')
    const act = [...allRoutes.filter((r) => r.category === 'action'), toggleThemeItem]
    return [
      { label: 'Navigation', items: nav },
      ...(env.length > 0 ? [{ label: 'Environment', items: env }] : []),
      { label: 'Actions', items: act },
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
