import type { LucideIcon } from '@/components/ui/solar-icons'
import { CardStat, type CardStatTone } from '@/components/ui'
import { cn } from '@/lib/utils'

export interface KpiStripItem {
  label: string
  sub?: string
  value: string
  unit?: string
  icon?: LucideIcon
  tone?: CardStatTone
}

/**
 * A row of key figures split by hairlines, not a row of separate cards. The caller supplies the panel
 * around it (a Card, or a card it already sits in); each cell draws only its right and bottom hairline
 * and the grid is pulled out by one pixel so the outer edge stays clean for any number of cells.
 */
export function KpiStrip({ items, className }: { items: KpiStripItem[]; className?: string }) {
  return (
    <div className={cn('overflow-hidden', className)}>
      <div className="-mb-px -mr-px grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-[repeat(auto-fit,minmax(9.25rem,1fr))]">
        {items.map(({ icon: Icon, ...item }) => (
          <div key={item.label} className="border-r border-b border-(--border-subtle) p-4">
            <CardStat
              label={item.label}
              sublabel={item.sub}
              value={item.value}
              unit={item.unit}
              tone={item.tone}
              icon={Icon ? <Icon size={18} aria-hidden="true" /> : undefined}
            />
          </div>
        ))}
      </div>
    </div>
  )
}
