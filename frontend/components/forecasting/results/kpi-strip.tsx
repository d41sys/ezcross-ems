import { TrendingUp, type LucideIcon } from '@/components/ui/solar-icons'
import { CardStat, type CardStatTone } from '@/components/ui'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { SkillScores } from './run-data'

export interface KpiStripItem {
  label: string
  sub?: string
  value: string
  unit?: string
  icon?: LucideIcon
  tone?: CardStatTone
}

export interface KpiStripProps {
  items: KpiStripItem[]
  className?: string
  skillScores?: SkillScores | null
  baselineLabel?: string
  unit?: string
}

function buildSkillItem(
  skillScores: SkillScores,
  baselineLabel?: string,
  unit?: string,
): KpiStripItem | null {
  const { rmseSkillPct, maeDelta, baselineRmse } = skillScores
  if (rmseSkillPct === null || !Number.isFinite(rmseSkillPct)) return null

  const sign = rmseSkillPct > 0 ? '+' : ''
  const tone: CardStatTone = rmseSkillPct > 0 ? 'success' : rmseSkillPct < 0 ? 'danger' : 'default'
  const parts: string[] = [baselineLabel ?? 'vs seasonal naive']
  if (maeDelta !== null && Number.isFinite(maeDelta)) {
    const maeSign = maeDelta > 0 ? '+' : ''
    parts.push(`ΔMAE ${maeSign}${formatNumber(maeDelta, 2)}${unit ? ` ${unit}` : ''}`)
  }
  if (baselineRmse !== null && Number.isFinite(baselineRmse)) {
    parts.push(`base RMSE ${formatNumber(baselineRmse, 2)}`)
  }

  return {
    label: 'Skill vs Naive',
    sub: parts.join(' · '),
    value: `${sign}${formatNumber(rmseSkillPct, 1)}`,
    unit: '%',
    icon: TrendingUp,
    tone,
  }
}

/**
 * A row of key figures split by hairlines, not a row of separate cards. The caller supplies the panel
 * around it (a Card, or a card it already sits in); each cell draws only its right and bottom hairline
 * and the grid is pulled out by one pixel so the outer edge stays clean for any number of cells.
 */
export function KpiStrip({ items, className, skillScores, baselineLabel, unit }: KpiStripProps) {
  const skillItem = skillScores ? buildSkillItem(skillScores, baselineLabel, unit) : null
  const allItems = skillItem ? [...items, skillItem] : items

  return (
    <div className={cn('overflow-hidden', className)}>
      <div className="-mb-px -mr-px grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-[repeat(auto-fit,minmax(9.25rem,1fr))]">
        {allItems.map(({ icon: Icon, ...item }) => (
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
