'use client'

import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Button, CloseWorkbenchIcon, HomeWorkbenchIcon, Link } from '@/components/ui'
import { getEnvironments } from '@/lib/api'
import { cn } from '@/lib/utils'
import { RESOURCE_PATHS, resourceOf, tabOf, useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { resourceEntry } from './resource-tabs'
import { TabLauncher } from './tab-launcher'

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
/** A tab of the header: 28 px tall; the active tab lifts cleanly onto --surface-bg with a 1 px hairline. */
const TAB = 'flex h-7 items-center rounded-sm border text-xs transition-colors duration-150'
const TAB_CURRENT = 'border-(--border-default) bg-(--surface-bg) font-medium text-(--text-default)'
const TAB_IDLE = 'border-transparent text-(--text-soft) hover:bg-(--surface-hover) hover:text-(--text-default)'

/** The open tabs of the signed-in account, and the tab that holds this page: an environment, a resource, or Home (both null). */
export function useTabInView(pathname: string) {
  const { data: session } = useSession()
  const owner = session?.user?.id
  const { tabs: storedTabs, resources: storedResources, active, owner: tabsOwner } = useEnvironmentTabsStore()
  // Stored tabs are drawn only once they are known to belong to the signed-in account.
  const mine = Boolean(owner && tabsOwner === owner)
  const tabs = mine ? storedTabs : []
  const resources = mine ? storedResources : []
  return { tabs, resources, environmentId: tabOf(pathname, { tabs, active }), resourceId: resourceOf(pathname) }
}

/** One entry of the strip, whichever kind of tab it is. */
interface StripTab {
  /** The `data-tab` of its link: the environment id, or the resource id. */
  key: string
  path: string
  environmentId?: number
}

/**
 * The header's tabs: a pinned Home tab, then one tab per open environment and per open resource
 * (datasets, documents, algorithms), then a launcher for adding more. Opening an environment or
 * resource adds its tab, an environment's tab returns to the page that was open last in it, and
 * tabs survive a restart. Many tabs scroll inside their own strip.
 */
export function EnvironmentTabs() {
  const pathname = usePathname() ?? ''
  const router = useRouter()
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const owner = session?.user?.id
  const { homePath, visit, activate, close, closeResource, reconcile, claim } = useEnvironmentTabsStore()
  const { tabs, resources, environmentId: activeId, resourceId } = useTabInView(pathname)

  useEffect(() => {
    void useEnvironmentTabsStore.persist.rehydrate()
  }, [])

  // Claim before recording the visit, and only once the account is known: a late session must not wipe the tab just opened.
  useEffect(() => {
    if (!owner) return
    claim(owner)
    visit(pathname)
  }, [owner, pathname, claim, visit])

  const unnamed = tabs.some((tab) => tab.name === undefined)
  const hasEnvironments = tabs.length > 0
  const hasTabs = hasEnvironments || resources.length > 0
  const checkedFor = useRef<string | undefined>(undefined)
  const activeTabRef = useRef<HTMLDivElement>(null)
  const stripRef = useRef<HTMLElement>(null)
  const scrollerRef = useRef<HTMLDivElement>(null)
  const [overflowEdge, setOverflowEdge] = useState<{ left: boolean; right: boolean }>({ left: false, right: false })

  const updateScrollEdges = useCallback(() => {
    const el = scrollerRef.current
    if (!el) return
    const left = el.scrollLeft > 2
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 2
    setOverflowEdge((prev) => (prev.left === left && prev.right === right ? prev : { left, right }))
  }, [])

  useEffect(() => {
    activeTabRef.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
    const frame = requestAnimationFrame(updateScrollEdges)
    return () => cancelAnimationFrame(frame)
  }, [activeId, resourceId, tabs.length, resources.length, updateScrollEdges])

  useEffect(() => {
    const el = scrollerRef.current
    if (!el) return
    updateScrollEdges()
    const observer = new ResizeObserver(updateScrollEdges)
    observer.observe(el)
    return () => observer.disconnect()
  }, [updateScrollEdges, tabs.length, resources.length])

  useEffect(() => {
    // Once per sign-in, and again for each new tab: stored tabs may name environments that were deleted or belong to another account.
    if (!token || !hasEnvironments || (!unnamed && checkedFor.current === token)) return
    let ignore = false
    // A failed read keeps the "Environment 12" fallback names; the next opened tab retries.
    getEnvironments(token).then(
      (list) => {
        if (ignore) return
        checkedFor.current = token
        reconcile(list)
      },
      () => {},
    )
    return () => {
      ignore = true
    }
  }, [unnamed, hasEnvironments, token, reconcile])

  const strip: StripTab[] = [
    ...tabs.map((tab) => ({ key: String(tab.id), path: tab.path, environmentId: tab.id })),
    ...resources.map((id) => ({ key: id, path: RESOURCE_PATHS[id] })),
  ]
  const inView = resourceId ?? (activeId === null ? null : String(activeId))

  function closeTab(closing: StripTab, group: HTMLElement | null) {
    const index = strip.indexOf(closing)
    const viewing = closing.key === inView
    // Closing the tab in view moves to its neighbour, or to Home when it was the last one.
    const neighbour = viewing ? (strip[index + 1] ?? strip[index - 1]) : undefined
    const staysInView = viewing ? neighbour?.key : inView
    // The close button is about to go; keyboard focus moves to the tab that stays in view.
    group?.querySelector<HTMLElement>(`[data-tab="${staysInView ?? 'home'}"]`)?.focus()
    if (closing.environmentId === undefined) closeResource(closing.key as keyof typeof RESOURCE_PATHS)
    else close(closing.environmentId)
    if (!viewing) return
    if (neighbour?.environmentId !== undefined) activate(neighbour.environmentId)
    else activate(null)
    router.push(neighbour?.path ?? homePath)
  }

  const closeFromShortcut = useEffectEvent((event: KeyboardEvent) => {
    if (!event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || event.key.toLowerCase() !== 'w') return
    event.preventDefault()
    if (event.repeat) return
    const activeTab = strip.find((tab) => tab.key === inView)
    if (activeTab) closeTab(activeTab, stripRef.current)
  })

  useEffect(() => {
    // The browser owns its window/tab shortcuts. Electron sends Command+W to the workbench.
    if (!navigator.userAgent.includes('Electron/')) return
    const onKeyDown = (event: KeyboardEvent) => closeFromShortcut(event)
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [])

  const onHome = inView === null

  return (
    <nav ref={stripRef} aria-label="Open tabs" data-testid="environment-tabs" className="flex min-w-0 flex-1 items-center gap-1">
      {/* On a Home page the tab leads to the dashboard, the way back from Forecasting or Schedules. */}
      <Link
        href={onHome ? '/dashboard' : homePath}
        animation="none"
        data-tab="home"
        onClick={() => activate(null)}
        aria-current={onHome ? 'page' : undefined}
        aria-label="Home"
        title="Home"
        className={cn(TAB, FOCUS, 'shrink-0 gap-1.5 px-2.5 max-sm:px-1.5 [&_svg]:size-3.5', onHome ? TAB_CURRENT : TAB_IDLE)}
      >
        <HomeWorkbenchIcon aria-hidden="true" className={cn(onHome && 'text-(--accent-text)')} />
        <span className="max-sm:hidden">Home</span>
      </Link>
      {hasTabs && <span aria-hidden="true" className="h-4 shrink-0 border-l border-(--border-default)" />}

      {/* Tabs compress gracefully first, then scroll horizontally with hidden scrollbars and edge fades only where overflow exists. */}
      <div
        ref={scrollerRef}
        onScroll={updateScrollEdges}
        onWheel={(event) => {
          const el = scrollerRef.current
          if (!el || el.scrollWidth <= el.clientWidth) return
          if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
            el.scrollLeft += event.deltaY
          }
        }}
        className={cn(
          '-my-1 flex min-w-0 items-center gap-1 overflow-x-auto py-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
          hasTabs && 'px-0.5',
          overflowEdge.left && overflowEdge.right && '[mask-image:linear-gradient(to_right,transparent,black_20px,black_calc(100%-20px),transparent)]',
          overflowEdge.left && !overflowEdge.right && '[mask-image:linear-gradient(to_right,transparent,black_20px,black)]',
          !overflowEdge.left && overflowEdge.right && '[mask-image:linear-gradient(to_right,black,black_calc(100%-20px),transparent)]',
        )}
      >
        {strip.map((tab) => {
          const resource = tab.environmentId === undefined ? resourceEntry(tab.key as keyof typeof RESOURCE_PATHS) : null
          const name = resource ? resource.label : (tabs.find((open) => open.id === tab.environmentId)?.name ?? `Environment ${tab.environmentId}`)
          const current = tab.key === inView
          return (
            <div key={tab.key} ref={current ? activeTabRef : undefined} className={cn(TAB, 'group min-w-[84px] max-w-28 flex-[0_1_auto] pr-[3px] sm:max-w-44', current ? TAB_CURRENT : TAB_IDLE)}>
              <Link
                href={tab.path}
                animation="none"
                data-tab={tab.key}
                onClick={() => tab.environmentId !== undefined && activate(tab.environmentId)}
                aria-current={current ? 'page' : undefined}
                title={name}
                className={cn('flex min-w-0 flex-1 items-center gap-1.5 rounded-[6px] py-1 pr-1 pl-2 text-xs text-inherit', FOCUS)}
              >
                {resource && <resource.icon aria-hidden="true" className="size-3.5 shrink-0" />}
                <span className="min-w-0 truncate">{name}</span>
              </Link>
              <Button
                variant="ghost"
                size="bare"
                onClick={() => closeTab(tab, stripRef.current)}
                aria-label={`Close ${name}`}
                className={cn(
                  'size-5 shrink-0 rounded-[3px] text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3',
                  !current && 'opacity-0 group-hover:opacity-100 focus-visible:opacity-100',
                )}
              >
                <CloseWorkbenchIcon aria-hidden="true" />
              </Button>
            </div>
          )
        })}
      </div>

      <TabLauncher />
    </nav>
  )
}
