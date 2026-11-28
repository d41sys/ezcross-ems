'use client'

import { useEffect, useRef } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { X } from 'lucide-react'
import { Button, Link } from '@/components/ui'
import { getEnvironments } from '@/lib/api'
import { cn } from '@/lib/utils'
import { environmentIdOf, useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { DigiresLogo } from './digires-logo'

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--focus-ring)'
const CURRENT = 'bg-(--surface-hover) font-medium text-(--text-default)'
const IDLE = 'text-(--text-soft) hover:bg-(--surface-hover) hover:text-(--text-default)'

/**
 * Home plus one tab per open environment, as in a desktop app: opening an environment adds its tab,
 * a tab returns to the page of that environment that was open last, and tabs survive a restart.
 * `homeHref` overrides where Home goes, for a page that was opened with its own way back.
 */
export function EnvironmentTabs({ className, homeHref }: { className?: string; homeHref?: string }) {
  const pathname = usePathname() ?? ''
  const router = useRouter()
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const owner = session?.user?.id
  const { tabs: storedTabs, owner: tabsOwner, homePath: lastHomePath, visit, close, reconcile, claim } = useEnvironmentTabsStore()
  // Stored tabs are drawn only once they are known to belong to the signed-in account.
  const tabs = owner && tabsOwner === owner ? storedTabs : []
  const homePath = homeHref ?? lastHomePath
  const activeId = environmentIdOf(pathname)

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
      (environments) => {
        if (ignore) return
        checkedFor.current = token
        reconcile(environments)
      },
      () => {},
    )
    return () => {
      ignore = true
    }
  }, [unnamed, hasTabs, token, reconcile])

  function closeTab(id: number) {
    const index = tabs.findIndex((tab) => tab.id === id)
    close(id)
    // Closing the tab in view moves to its neighbour, or Home when it was the last one.
    if (id === activeId) router.push((tabs[index + 1] ?? tabs[index - 1])?.path ?? homePath)
  }

  return (
    <nav
      aria-label="Open environments"
      data-testid="environment-tabs"
      // Many tabs scroll sideways inside the bar; the padding keeps focus rings from being cut off.
      className={cn('-m-1 flex min-w-0 items-center gap-0.5 overflow-x-auto p-1', className)}
    >
      <Link
        href={homePath}
        animation="none"
        aria-label="Home"
        aria-current={activeId === null ? 'page' : undefined}
        className={cn('flex size-7 shrink-0 items-center justify-center rounded-md hover:bg-(--surface-hover)', FOCUS)}
      >
        <DigiresLogo variant="mark" size={18} label={null} />
      </Link>

      {tabs.map((tab) => {
        const name = tab.name ?? `Environment ${tab.id}`
        const current = tab.id === activeId
        return (
          <div
            key={tab.id}
            ref={current ? activeTabRef : undefined}
            className={cn('flex h-7 max-w-44 min-w-16 items-center rounded-md pr-1 text-sm transition-colors duration-150', current ? CURRENT : IDLE)}
          >
            <Link
              href={tab.path}
              animation="none"
              aria-current={current ? 'page' : undefined}
              title={name}
              className={cn('block min-w-0 flex-1 truncate rounded-md py-1 pr-1 pl-2.5 text-inherit', FOCUS)}
            >
              {name}
            </Link>
            <Button
              variant="ghost"
              size="bare"
              onClick={() => closeTab(tab.id)}
              aria-label={`Close ${name}`}
              className="size-5 shrink-0 rounded text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3"
            >
              <X aria-hidden="true" />
            </Button>
          </div>
        )
      })}
    </nav>
  )
}
