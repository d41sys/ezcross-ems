'use client'

import { Building2, Cable, Network, Zap, CircuitBoard } from 'lucide-react'
import { Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import type { TopologyNodeType } from '@/lib/network-topology'

export const TOPOLOGY_NODE_TYPE_STYLES: Record<
  TopologyNodeType,
  { indicatorClass: string; icon: typeof Zap }
> = {
  'grid-source': { indicatorClass: 'bg-(--node-grid)', icon: Zap },
  'substation': { indicatorClass: 'bg-(--node-grid)', icon: Network },
  transformer: { indicatorClass: 'bg-(--warning-solid)', icon: Cable },
  'lv-bus': { indicatorClass: 'bg-(--success-solid)', icon: CircuitBoard },
  building: { indicatorClass: 'bg-(--interactive-primary-bg)', icon: Building2 },
}

interface TopologyNodeCardProps {
  id: string
  type: TopologyNodeType
  label: string
  capacity_kw?: number
  utilization_pct?: number
  voltage_level?: string
  selected?: boolean
  highlighted?: boolean
  onClick?: () => void
  onDoubleClick?: () => void
  onMouseEnter?: () => void
  onMouseLeave?: () => void
}

export function TopologyNodeCard({
  type,
  label,
  capacity_kw,
  utilization_pct,
  voltage_level,
  selected = false,
  highlighted = false,
  onClick,
  onDoubleClick,
  onMouseEnter,
  onMouseLeave,
}: TopologyNodeCardProps) {
  const config = TOPOLOGY_NODE_TYPE_STYLES[type]
  const Icon = config.icon

  return (
    <div
      role="button"
      tabIndex={0}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick?.() } }}
      className={cn(
        'rounded-lg border px-3 py-2 cursor-pointer',
        'transition-[border-color,background-color] duration-150 ease-[cubic-bezier(0.32,0.72,0,1)]',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        selected
          ? 'border-(--interactive-primary-bg) bg-(--interactive-primary-bg)/8'
          : highlighted
            ? 'border-(--border-strong) bg-(--surface-subtle)'
            : 'border-(--border-subtle) bg-(--surface-bg)',
        'hover:border-(--border-strong)',
      )}
      onClick={onClick}
      onDoubleClick={onDoubleClick}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
    >
      <div className="flex items-center gap-2">
        <div
          className={cn('flex h-5 w-5 shrink-0 items-center justify-center rounded-sm', config.indicatorClass)}
        >
          <Icon className="h-3 w-3 text-(--interactive-primary-text)" strokeWidth={1.8} aria-hidden="true" />
        </div>
        <Text size="sm" weight="medium" truncate>{label}</Text>
      </div>
      <div className="flex gap-2">
        {voltage_level && (
          <Text size="sm" tone="soft" mono>{voltage_level}</Text>
        )}
        {capacity_kw != null && (
          <Text size="sm" tone="soft" mono>{capacity_kw} kW</Text>
        )}
        {utilization_pct != null && (
          <Text size="sm" tone="soft" mono>{utilization_pct}%</Text>
        )}
      </div>
    </div>
  )
}
