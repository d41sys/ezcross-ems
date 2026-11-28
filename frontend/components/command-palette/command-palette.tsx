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
} from 'lucide-react'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandFooter } from '@/components/ui'
import { useTheme } from 'next-themes'
import { openPanel, type PanelId } from '@/components/layout/side-panels'

interface RouteItem {
  id: string
  label: string
  description: string
  href: string
  /** Opens this side panel over the current page instead of going to `href`. */
  panel?: PanelId
  icon: LucideIcon
  category: 'navigation' | 'environment' | 'action'
}

const NAVIGATION_ROUTES: RouteItem[] = [
  { id: 'dashboard', label: 'Dashboard', description: 'Overview and quick start', href: '/dashboard', icon: LayoutDashboard, category: 'navigation' },
  // Experiments is hidden from navigation for now (route stays reachable) — see frontend/TODO.md.
  { id: 'forecasting', label: 'Forecasting', description: 'Forecast tasks and runs', href: '/forecasting', icon: TrendingUp, category: 'navigation' },
  { id: 'optimization', label: 'Optimization', description: 'Optimization runs and comparisons', href: '/optimization', icon: Gauge, category: 'navigation' },
  { id: 'datasets', label: 'Datasets', description: 'Upload and manage data files', href: '', panel: 'data', icon: Database, category: 'navigation' },
  { id: 'schedules', label: 'Schedules', description: 'Automation and cron schedules', href: '/schedules', icon: CalendarClock, category: 'navigation' },
  { id: 'docs', label: 'Docs', description: 'Design-system guidance and EU AI Act compliance', href: '', panel: 'docs', icon: BookText, category: 'navigation' },
  { id: 'settings', label: 'Settings', description: 'Workspace and account settings', href: '/dashboard/settings', icon: Settings, category: 'navigation' },
  { id: 'workspaces', label: 'Workspaces', description: 'Manage team access', href: '/workspaces', icon: LayoutDashboard, category: 'navigation' },
  { id: 'library', label: 'Library', description: 'Datasets, simulations, and references', href: '/dashboard/library', icon: BookOpen, category: 'navigation' },
]

const ENVIRONMENT_ROUTES: Omit<RouteItem, 'href'>[] = [
  { id: 'env-energy', label: 'Energy System', description: 'Canvas editor for energy nodes', icon: Zap, category: 'environment' },
  { id: 'env-buildings', label: 'Building Info', description: 'Building details and parameters', icon: Building2, category: 'environment' },
  { id: 'env-simulations', label: 'Simulations', description: 'Run and compare simulations', icon: Play, category: 'environment' },
  { id: 'env-visualization', label: 'Visualization', description: 'Charts and performance graphs', icon: BarChart2, category: 'environment' },
  { id: 'env-comparison', label: 'Comparison', description: 'Compare algorithms and runs', icon: GitCompare, category: 'environment' },
]

const ACTION_ROUTES: RouteItem[] = [
  { id: 'new-forecast', label: 'New Forecast', description: 'Set up a new forecasting task', href: '/forecasting/new', icon: TrendingUp, category: 'action' },
  { id: 'new-optimization', label: 'New Optimization Run', description: 'Configure and run an optimization', href: '/optimization/new', icon: Gauge, category: 'action' },
  { id: 'new-schedule', label: 'New Schedule', description: 'Create a recurring automation schedule', href: '/schedules', icon: CalendarClock, category: 'action' },
  { id: 'upload-dataset', label: 'Upload Dataset', description: 'Import a new data file', href: '', panel: 'data', icon: Database, category: 'action' },
  { id: 'new-workspace', label: 'New Workspace', description: 'Create a new planning workspace', href: '/workspaces', icon: Plus, category: 'action' },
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
    label: theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode',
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
    else if (item.panel) openPanel(item.panel)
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
