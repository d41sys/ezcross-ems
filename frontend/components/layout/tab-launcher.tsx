'use client'

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import {
  BellWorkbenchIcon,
  Button,
  CommunityEnvIcon,
  CompareRunsIcon,
  DriversChartIcon,
  EnvironmentsIcon,
  ForecastingAlgorithmsIcon,
  Kbd,
  Link,
  MonitoringWorkbenchIcon,
  PlusWorkbenchIcon,
  SearchWorkbenchIcon,
  UsageMeterIcon,
  type WorkbenchIcon,
} from '@/components/ui'
import { useCommandPalette } from '@/components/command-palette'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { RESOURCES } from './resource-tabs'

const PLANNING_TOOLS: Array<{ id: string; label: string; href: string; icon: WorkbenchIcon }> = [
  { id: 'tariffs', label: 'Structured Tariffs', href: '/dashboard/tariffs', icon: UsageMeterIcon },
  { id: 'market-prices', label: 'Market Prices', href: '/dashboard/market-prices', icon: ForecastingAlgorithmsIcon },
  { id: 'alerts', label: 'Alerts & Data Quality', href: '/dashboard/alerts', icon: BellWorkbenchIcon },
  { id: 'portfolio', label: 'Portfolio & Reports', href: '/dashboard/portfolio', icon: DriversChartIcon },
  { id: 'analytics-studio', label: 'Analytics Studio', href: '/dashboard/analytics-studio', icon: DriversChartIcon },
  { id: 'study-pipeline', label: 'Study Pipeline', href: '/dashboard/study-pipeline', icon: CompareRunsIcon },
  { id: 'district-planning', label: 'District Planning', href: '/dashboard/district-planning', icon: CommunityEnvIcon },
  { id: 'integrations', label: 'Integrations', href: '/dashboard/integrations', icon: MonitoringWorkbenchIcon },
]

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
const ROW = cn(
  'flex h-8 w-full items-center gap-2.5 rounded-md px-2 text-sm whitespace-nowrap text-(--text-soft) transition-colors duration-150',
  'hover:bg-(--surface-hover) hover:text-(--text-default) [&_svg]:size-4 [&_svg]:shrink-0',
  FOCUS,
)

/**
 * The plus at the end of the tabs. It opens a launcher with the ways to add a tab: an environment, or
 * a resource (datasets, documents, forecasting algorithms, optimization algorithms). A mouse reveals
 * it by hovering, the keyboard by focusing the button, and a click or tap keeps it open until Escape,
 * a second click, or a click elsewhere. Each entry is a link to the resource's own page, whose tab
 * then opens in the strip.
 */
export function TabLauncher() {
  const activate = useEnvironmentTabsStore((state) => state.activate)
  const { openCommandPalette } = useCommandPalette()
  const [open, setOpen] = useState(false)
  const [offset, setOffset] = useState(0)
  const pinned = useRef(false)
  const pointerDown = useRef(false)
  const returningFocus = useRef(false)
  const closeTimer = useRef<number | undefined>(undefined)
  const rootRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const listId = useId()

  const position = useCallback(() => {
    const left = rootRef.current?.getBoundingClientRect().left ?? 0
    const width = Math.min(240, window.innerWidth - 16)
    setOffset(Math.max(8, Math.min(left, window.innerWidth - width - 8)) - left)
  }, [])

  const show = useCallback(() => {
    clearTimeout(closeTimer.current)
    position()
    setOpen(true)
  }, [position])
  const hide = useCallback(() => {
    clearTimeout(closeTimer.current)
    pinned.current = false
    setOpen(false)
  }, [])
  const hideSoon = () => {
    clearTimeout(closeTimer.current)
    if (!pinned.current) closeTimer.current = window.setTimeout(hide, 150)
  }

  useEffect(() => () => clearTimeout(closeTimer.current), [])

  // A tap or click elsewhere closes the launcher, pinned or not.
  useEffect(() => {
    if (!open) return
    window.addEventListener('resize', position)
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) hide()
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      window.removeEventListener('resize', position)
    }
  }, [open, hide, position])

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === 'Escape' && open) {
      event.stopPropagation()
      hide()
      // Returning focus to the plus must not reveal the launcher again.
      returningFocus.current = true
      buttonRef.current?.focus()
      returningFocus.current = false
      return
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const items = Array.from(rootRef.current?.querySelectorAll<HTMLElement>('a[href]') ?? [])
    if (items.length === 0 && event.key === 'ArrowDown') {
      show()
      return
    }
    if (items.length === 0) return
    event.preventDefault()
    const at = items.indexOf(document.activeElement as HTMLElement)
    const next = event.key === 'ArrowDown' ? (at + 1) % items.length : (at <= 0 ? items.length : at) - 1
    items[next].focus()
  }

  return (
    <div
      ref={rootRef}
      className="relative shrink-0"
      onPointerEnter={(event) => event.pointerType === 'mouse' && show()}
      onPointerLeave={(event) => event.pointerType === 'mouse' && hideSoon()}
      onPointerDownCapture={() => {
        pointerDown.current = true
      }}
      onPointerUp={() => {
        pointerDown.current = false
      }}
      onPointerCancel={() => {
        pointerDown.current = false
      }}
      // Keyboard focus reveals the launcher; focus that comes from a press is left to the click.
      onFocus={() => !pointerDown.current && !returningFocus.current && show()}
      onBlur={(event) => {
        if (!rootRef.current?.contains(event.relatedTarget as Node | null)) hide()
      }}
      onKeyDown={onKeyDown}
    >
      <Button
        ref={buttonRef}
        variant="ghost"
        size="bare"
        aria-label="Open a tab"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        title="Open a tab"
        onClick={() => {
          if (open && !pinned.current) {
            pinned.current = true
            return
          }
          if (open) {
            hide()
            return
          }
          pinned.current = true
          show()
        }}
        className={cn(
          'size-7 rounded-sm border border-transparent text-(--text-soft) transition-colors duration-150 hover:border-(--border-default) hover:bg-(--surface-bg) hover:text-(--text-default) [&_svg]:size-3.5',
          open && 'border-(--border-default) bg-(--surface-bg) text-(--text-default)',
        )}
      >
        <PlusWorkbenchIcon aria-hidden="true" />
      </Button>

      {open && (
        // The padding bridges the gap to the button, so the pointer can cross it without closing the launcher.
        <div className="absolute top-full z-50 pt-1" style={{ left: offset }}>
          <div id={listId} role="group" aria-label="Open in a tab" className="flex w-60 max-w-[calc(100vw-1rem)] flex-col gap-0.5 rounded-lg border border-(--border-default) bg-(--surface-bg) p-1 shadow-none">
            <Link
              href="/environments"
              animation="none"
              variant="subtle"
              title="Open or create an environment"
              onClick={() => {
                activate(null)
                hide()
              }}
              className={ROW}
            >
              <EnvironmentsIcon aria-hidden="true" />
              Environments
            </Link>
            <div aria-hidden="true" className="my-1 border-t border-(--border-default)" />
            {RESOURCES.map(({ id, label, href, icon: Icon }) => (
              <Link key={id} href={href} animation="none" variant="subtle" onClick={hide} className={ROW}>
                <Icon aria-hidden="true" />
                {label}
              </Link>
            ))}
            <div aria-hidden="true" className="my-1 border-t border-(--border-default)" />
            <div className="px-2 py-1 text-[11px] font-medium text-(--text-muted)">Planning &amp; Analysis</div>
            {PLANNING_TOOLS.map(({ id, label, href, icon: Icon }) => (
              <Link
                key={id}
                href={href}
                animation="none"
                variant="subtle"
                onClick={() => {
                  activate(null)
                  hide()
                }}
                className={ROW}
              >
                <Icon aria-hidden="true" />
                {label}
              </Link>
            ))}
            <div aria-hidden="true" className="my-1 border-t border-(--border-default)" />
            <Button
              type="button"
              variant="ghost"
              size="bare"
              onClick={() => {
                hide()
                openCommandPalette()
              }}
              className={cn(ROW, 'justify-between pr-[5px] text-xs text-(--text-muted)')}
            >
              <span className="inline-flex items-center gap-2">
                <SearchWorkbenchIcon aria-hidden="true" className="size-3.5" />
                All studios…
              </span>
              <Kbd className="rounded-[3px]">⌘K</Kbd>
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
