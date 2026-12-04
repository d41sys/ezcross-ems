import { memo } from 'react'
import type { LucideIcon } from '@/components/ui/solar-icons'
import { Card, CardContent, CardStat, type CardStatTone } from '@/components/ui'

export interface ResultsKpiCardProps {
  label: string
  sub?: string
  value: string
  unit?: string
  icon?: LucideIcon
  /** Colours the figure and the icon tile: quality (success/warning/danger) or metric family (blue/yellow/violet). */
  tone?: CardStatTone
}

export const ResultsKpiCard = memo(function ResultsKpiCard({
  label,
  sub,
  value,
  unit,
  icon: Icon,
  tone = 'default',
}: ResultsKpiCardProps) {
  return (
    <Card>
      <CardContent className="p-4">
        <CardStat
          label={label}
          sublabel={sub}
          value={value}
          unit={unit}
          tone={tone}
          icon={Icon ? <Icon size={18} aria-hidden="true" /> : undefined}
        />
      </CardContent>
    </Card>
  )
})
