'use client'

import { useEffect, useRef } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Home, Plus, X } from 'lucide-react'
import { Button, Link } from '@/components/ui'
import { getEnvironments } from '@/lib/api'
import { cn } from '@/lib/utils'
import { tabOf, useEnvironmentTabsStore } from '@/stores/environment-tabs-store'

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
/** A tab of the header: 28 px tall; the one in view is a filled chip with no border. */
const TAB = 'flex h-7 shrink-0 items-center rounded-md text-sm transition-colors duration-150'
const TAB_CURRENT = 'bg-(--surface-200) font-medium text-(--text-default)'
const TAB_IDLE = 'text-(--text-soft) hover:bg-(--surface-hover) hover:text-(--text-default)'

/** The open tabs of the signed-in account, and the environment whose tab holds this page (null: Home). */
export function useTabInView(pathname: string) {
  const { data: session } = useSession()
  const owner = session?.user?.id
  const { tabs: storedTabs, active, owner: tabsOwner } = useEnvironmentTabsStore()
  // Stored tabs are drawn only once they are known to belong to the signed-in account.
  const tabs = owner && tabsOwner === owner ? storedTabs : []
  return { tabs, environmentId: tabOf(pathname, { tabs, active }) }
}

/**
 * The header's tabs: a pinned Home tab, then one tab per open environment, then a button that leads
 * to the list of environments. Opening an environment adds its tab, a tab returns to the page that
 * was open last in it, and tabs survive a restart. Many tabs scroll inside their own strip.
 */
export function EnvironmentTabs() {
  const pathname = usePathname() ?? ''
  const router = useRouter()
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const owner = session?.user?.id
  const { homePath, visit, activate, close, reconcile, claim } = useEnvironmentTabsStore()
  const { tabs, environmentId: activeId } = useTabInView(pathname)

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
  const hasTabs = tabs.length > 0
  const checkedFor = useRef<string | undefined>(undefined)
  const activeTabRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    activeTabRef.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [activeId, tabs.length])

  useEffect(() => {
    // Once per sign-in, and again for each new tab: stored tabs may name environments that were deleted or belong to another account.
    if (!token || !hasTabs || (!unnamed && checkedFor.current === token)) return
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
  }, [unnamed, hasTabs, token, reconcile])

  function closeTab(id: number, group: HTMLElement | null) {
    const index = tabs.findIndex((tab) => tab.id === id)
    // Closing the tab in view moves to its neighbour, or to Home when it was the last one.
    const next = id === activeId ? (tabs[index + 1] ?? tabs[index - 1])?.id ?? null : activeId
    // The close button is about to go; keyboard focus moves to the tab that stays in view.
    group?.querySelector<HTMLElement>(`[data-tab="${next ?? 'home'}"]`)?.focus()
    close(id)
    if (id !== activeId) return
    activate(next)
    router.push(tabs.find((tab) => tab.id === next)?.path ?? homePath)
  }

  const onHome = activeId === null

  return (
    <nav aria-label="Open tabs" data-testid="environment-tabs" className="flex min-w-0 flex-1 items-center gap-1">
      {/* On a Home page the tab leads to the dashboard, the way back from Forecasting or Schedules. */}
      <Link
        href={onHome ? '/dashboard' : homePath}
        animation="none"
        data-tab="home"
        onClick={() => activate(null)}
        aria-current={onHome ? 'page' : undefined}
        aria-label="Home"
        title="Home"
        className={cn(TAB, FOCUS, 'w-7 justify-center [&_svg]:size-3.5', onHome ? TAB_CURRENT : TAB_IDLE)}
      >
        <Home aria-hidden="true" />
      </Link>
      {hasTabs && <span aria-hidden="true" className="h-4 shrink-0 border-l border-(--border-default)" />}

      {/* Many tabs scroll here, so Home, the plus and the controls on the right stay in place; tabs cut off at an edge fade out. The padding keeps focus rings from being cut off. */}
      <div
        className={cn(
          '-my-1 flex min-w-0 items-center gap-1 overflow-x-auto py-1',
          hasTabs && 'px-1 [mask-image:linear-gradient(to_right,transparent,black_6px,black_calc(100%-6px),transparent)]',
        )}
      >
        {tabs.map((tab) => {
          const name = tab.name ?? `Environment ${tab.id}`
          const current = tab.id === activeId
          return (
            <div key={tab.id} ref={current ? activeTabRef : undefined} className={cn(TAB, 'group max-w-28 min-w-20 pr-0.5 sm:max-w-44', current ? TAB_CURRENT : TAB_IDLE)}>
              <Link
                href={tab.path}
                animation="none"
                data-tab={tab.id}
                onClick={() => activate(tab.id)}
                aria-current={current ? 'page' : undefined}
                title={name}
                className={cn('block min-w-0 flex-1 truncate rounded-md py-1 pr-1 pl-2.5 text-inherit', FOCUS)}
              >
                {name}
              </Link>
              <Button
                variant="ghost"
                size="bare"
                onClick={(event) => closeTab(tab.id, event.currentTarget.closest('[data-testid=environment-tabs]'))}
                aria-label={`Close ${name}`}
                className={cn(
                  'size-5 shrink-0 rounded text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3',
                  !current && 'opacity-0 group-hover:opacity-100 focus-visible:opacity-100',
                )}
              >
                <X aria-hidden="true" />
              </Button>
            </div>
          )
        })}
      </div>

      <Link
        href="/environments"
        animation="none"
        onClick={() => activate(null)}
        aria-label="Open an environment"
        title="Open an environment"
        className={cn(TAB, FOCUS, TAB_IDLE, 'w-7 justify-center [&_svg]:size-3.5')}
      >
        <Plus aria-hidden="true" />
      </Link>
    </nav>
  )
}
