import { Link, Separator, Text, SlidingHighlight } from '@/components/ui'
import { cn } from '@/lib/utils'
import { TOC_GROUPS, type DocTab } from './content'

interface DocumentContentsRailProps {
  /** Highlighted section id; `null` while a tab without rail sections is open. */
  activeId: string | null
  onNavigate: (tab: DocTab, id: string) => void
}

const INDEXED_TOC_GROUPS = (() => {
  let index = 0
  return TOC_GROUPS.map((group) => ({
    ...group,
    sections: group.sections.map((section) => {
      index += 1
      return { ...section, number: String(index).padStart(2, '0') }
    }),
  }))
})()

/** Sticky "On this page" rail: numbered links grouped by tab (design system, compliance) plus related pages. */
export function DocumentContentsRail({ activeId, onNavigate }: DocumentContentsRailProps) {
  return (
    <nav aria-label="On this page" className="relative isolate flex flex-col gap-4 lg:sticky lg:top-6 lg:self-start">
      {/* One hover box glides between every section link, across both groups. */}
      <SlidingHighlight items="[data-slot=docs-toc-link]" className="rounded-md bg-(--surface-hover)" />
      {INDEXED_TOC_GROUPS.map((group) => (
        <div key={group.tab} className="flex flex-col gap-1.5">
          <Text variant="eyebrow" as="p" className="px-2">
            {group.title}
          </Text>
          <ol className="flex flex-col gap-px">
            {group.sections.map((section) => {
              const Icon = section.icon
              const active = activeId === section.id
              return (
                <li key={section.id}>
                  <Link
                    data-slot="docs-toc-link"
                    href={`#${section.id}`}
                    animation="none"
                    variant="subtle"
                    aria-current={active ? 'location' : undefined}
                    onClick={(event) => {
                      event.preventDefault()
                      onNavigate(group.tab, section.id)
                    }}
                    className={cn(
                      'flex w-full items-center gap-2.5 rounded-md px-2 py-2',
                      active && 'bg-(--surface-hover) text-(--text-default)',
                    )}
                  >
                    <Text as="span" mono size="xs" tone="muted" className="w-4 shrink-0">
                      {section.number}
                    </Text>
                    <Icon className="size-4 shrink-0" aria-hidden="true" />
                    <Text as="span" variant="inherit" truncate>
                      {section.title}
                    </Text>
                  </Link>
                </li>
              )
            })}
          </ol>
        </div>
      ))}
      <Separator variant="fade" />
      <div className="flex flex-col gap-2 px-2">
        <Text variant="eyebrow" as="p">
          Related
        </Text>
        <Link href="/dashboard" size="sm" variant="subtle">
          Dashboard
        </Link>
      </div>
    </nav>
  )
}
