'use client'

import type { ComponentType } from 'react'
import { Building2, CircuitBoard, Network, Zap } from '@/components/ui/solar-icons'
import { Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import type { TopologyNodeType } from '@/lib/network-topology'
import { CHIP_COLORS } from './nodes/building-node'

interface TopologyIconProps {
  className?: string
  strokeWidth?: number
  'aria-hidden'?: boolean | 'true' | 'false'
}

/** The transformer's standard symbol: two interlocking windings. */
function TransformerIcon({ className, strokeWidth = 1.8, ...rest }: TopologyIconProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={strokeWidth} className={className} {...rest}>
      <circle cx="9" cy="12" r="5.5" />
      <circle cx="15" cy="12" r="5.5" />
    </svg>
  )
}

export const TOPOLOGY_NODE_TYPE_STYLES: Record<
  TopologyNodeType,
  { indicatorClass: string; icon: ComponentType<TopologyIconProps> }
> = {
  'grid-source': { indicatorClass: 'bg-(--node-grid)', icon: Zap },
  'substation': { indicatorClass: 'bg-(--node-grid)', icon: Network },
  transformer: { indicatorClass: 'bg-(--warning-solid)', icon: TransformerIcon },
  'lv-bus': { indicatorClass: 'bg-(--success-solid)', icon: CircuitBoard },
  building: { indicatorClass: 'bg-(--interactive-primary-bg)', icon: Building2 },
}

interface TopologyInteractionProps {
  selected?: boolean
  highlighted?: boolean
  onClick?: () => void
  onDoubleClick?: () => void
  onMouseEnter?: () => void
  onMouseLeave?: () => void
}

interface TopologyNodeCardProps extends TopologyInteractionProps {
  id: string
  type: TopologyNodeType
  label: string
  capacity_kw?: number
  utilization_pct?: number
  voltage_level?: string
  /** Further figures for the line under the name, such as the building's average demand. */
  detail?: string
  /** What is installed here, in the editor's asset notation: a tag and its size. */
  assets?: Array<{ label: string; value: string }>
}

const FOCUS =
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background'

function activate(onClick?: () => void) {
  return (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onClick?.()
    }
  }
}

export function TopologyNodeCard({
  type,
  label,
  capacity_kw,
  utilization_pct,
  voltage_level,
  detail,
  assets,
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
      aria-pressed={selected}
      onKeyDown={activate(onClick)}
      className={cn(
        'flex h-full flex-col justify-center gap-1 rounded-lg border px-3 py-2 cursor-pointer',
        'transition-[border-color,background-color] duration-150 ease-[cubic-bezier(0.32,0.72,0,1)]',
        FOCUS,
        selected
          ? 'border-(--interactive-primary-bg) bg-(--interactive-selected-bg)'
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
        {detail && (
          <Text size="sm" tone="soft" mono truncate>{detail}</Text>
        )}
      </div>
      {assets && assets.length > 0 && (
        <ul className="mt-0.5 flex flex-col gap-1" aria-label="Installed assets">
          {assets.map((asset, index) => (
            <li key={`${asset.label}-${index}`} className="flex items-center gap-2">
              <span
                className="flex h-5 min-w-11 shrink-0 items-center justify-center rounded-md px-1.5 text-xs font-medium leading-none"
                style={CHIP_COLORS[asset.label] ?? { background: 'var(--surface-subtle)', color: 'var(--text-muted)' }}
              >
                {asset.label}
              </span>
              <Text size="sm" tone="soft" mono truncate>{asset.value}</Text>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

interface TopologyBusBarProps extends TopologyInteractionProps {
  label: string
  voltage_level?: string
}

/** A bus is drawn as a bar, as on a single-line diagram: feeders hang from it or land on it. */
export function TopologyBusBar({
  label,
  voltage_level,
  selected = false,
  highlighted = false,
  onClick,
  onDoubleClick,
  onMouseEnter,
  onMouseLeave,
}: TopologyBusBarProps) {
  return (
    <div
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      aria-label={voltage_level ? `${label}, ${voltage_level}` : label}
      onKeyDown={activate(onClick)}
      className={cn(
        'flex h-full w-full cursor-pointer items-center justify-center gap-1.5 rounded-sm px-3 transition-[background-color] duration-150',
        FOCUS,
        selected
          ? 'bg-(--interactive-primary-bg) text-(--interactive-primary-text)'
          : highlighted
            ? 'bg-(--text-default) text-(--surface-bg)'
            : 'bg-(--text-soft) text-(--surface-bg) hover:bg-(--text-default)',
      )}
      onClick={onClick}
      onDoubleClick={onDoubleClick}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
    >
      <Text as="span" size="sm" weight="medium" truncate className="text-inherit">{label}</Text>
      {voltage_level && <Text as="span" size="sm" mono className="shrink-0 text-inherit opacity-80">{voltage_level}</Text>}
    </div>
  )
}
