'use client'

import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { Badge, Text } from '@/components/ui'
import type { NodeResultOverlay } from '../diagram-results-overlay'
import { NodeResultBadge } from './node-result-badge'

interface NodeShellProps {
  selected: boolean
  enabled?: boolean
  /** CSS colour (token var) for the selected border. */
  accentColor: string
  /** CSS colour (token var / color-mix) for the selected halo ring. */
  glowColor: string
  icon: ReactNode
  /** CSS colour (token var) for the icon tile. */
  iconBg: string
  label: string
  spec?: string
  specColor?: string
  showSpec?: boolean
  badge?: ReactNode
  resultOverlay?: NodeResultOverlay
  children?: ReactNode
  className?: string
}

export function NodeShell({
  selected,
  enabled = true,
  accentColor,
  glowColor,
  icon,
  iconBg,
  label,
  spec,
  specColor = 'text-(--text-soft)',
  showSpec = true,
  badge,
  resultOverlay,
  children,
  className,
}: NodeShellProps) {
  const isDisabled = !enabled

  return (
    <div
      style={{
        borderColor: selected ? accentColor : 'transparent',
        boxShadow: selected ? `0 0 0 1px ${glowColor}` : 'none',
        opacity: enabled ? 1 : 0.72,
        filter: enabled ? 'none' : 'grayscale(0.85) saturate(0.35)',
        transition: 'border-color 0.15s ease, box-shadow 0.15s ease, opacity 0.2s ease, filter 0.2s ease',
      }}
      className={cn('relative flex rounded-[12px] border p-0', className)}
    >
      <div
        className={cn(
          'group relative w-[200px] overflow-hidden rounded-[12px] border pb-1 transition-[background-color,border-color] duration-150',
          enabled
            ? 'border-(--border-subtle) bg-(--surface-bg) hover:border-(--border-default)'
            : 'border-(--border-subtle) bg-(--surface-subtle)',
        )}
      >
        {isDisabled && (
          <>
            <div className="pointer-events-none absolute inset-0 z-10 bg-[repeating-linear-gradient(-45deg,color-mix(in_srgb,var(--status-gray)_8%,transparent)_0px,color-mix(in_srgb,var(--status-gray)_8%,transparent)_8px,transparent_8px,transparent_16px)]" />
            <Badge variant="neutral" size="xs" shape="rounded" className="absolute right-2 top-2 z-20">
              Inactive
            </Badge>
          </>
        )}
        <div className="flex items-center rounded-t-[12px] px-3 pb-2 pt-3">
          <div
            style={{ backgroundColor: iconBg }}
            className="mr-2 flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] text-(--interactive-primary-text)"
          >
            {icon}
          </div>
          <div className="mr-1 flex min-w-0 grow items-center truncate">
            <Text size="base" weight="semibold" truncate>{label}</Text>
          </div>
          {badge}
        </div>
        {spec && showSpec && (
          <div className="mb-1 px-3 py-1">
            <div className="flex h-7 items-center rounded-[6px] bg-(--surface-subtle) px-2">
              <Text mono size="sm" className={specColor}>{spec}</Text>
            </div>
          </div>
        )}
        {children && <div className="px-3 pb-2">{children}</div>}
        {resultOverlay && (
          <div className="px-3 pb-2">
            <NodeResultBadge overlay={resultOverlay} />
          </div>
        )}
      </div>
    </div>
  )
}
