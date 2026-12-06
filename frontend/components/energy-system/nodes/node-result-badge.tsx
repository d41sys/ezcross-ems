'use client'

import { Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import type { NodeResultOverlay, ResultStatusTone } from '../diagram-results-overlay'

const TONE_CLASSES: Record<ResultStatusTone, string> = {
  neutral: 'border-(--border-default) bg-(--surface-bg) text-(--text-default)',
  success: 'border-(--success-border) bg-(--success-surface) text-(--success-foreground)',
  warning: 'border-(--warning-border) bg-(--warning-surface) text-(--warning-foreground)',
  danger: 'border-(--danger-border) bg-(--danger-surface) text-(--danger-foreground)',
  info: 'border-(--info-border) bg-(--info-surface) text-(--info-foreground)',
}

interface NodeResultBadgeProps {
  overlay: NodeResultOverlay
  compact?: boolean
  className?: string
}

/**
 * Compact hairline metric pill rendered on schematic nodes when the Results overlay is active.
 * Follows DESIGN.md: 11px type, tabular-nums, hairline borders, zero drop shadows.
 */
export function NodeResultBadge({ overlay, compact = false, className }: NodeResultBadgeProps) {
  return (
    <div
      data-slot="node-result-overlay"
      className={cn(
        'flex flex-col gap-0.5 rounded-[6px] border px-2 py-1 shadow-none',
        TONE_CLASSES[overlay.tone],
        compact ? 'mt-1 min-w-[76px] items-center text-center' : 'mt-1 w-full',
        className,
      )}
    >
      <div className={cn('flex items-center gap-1.5', compact ? 'justify-center' : 'justify-between')}>
        <Text as="span" className="text-[11px] font-semibold leading-tight tabular-nums text-current whitespace-nowrap">
          {overlay.primaryLabel}
        </Text>
        {overlay.secondaryLabel && (
          <Text as="span" className="text-[11px] font-medium leading-tight tabular-nums opacity-85 whitespace-nowrap">
            {overlay.secondaryLabel}
          </Text>
        )}
      </div>
      {overlay.deltaLabel && (
        <Text as="span" className="text-[11px] font-medium leading-tight tabular-nums opacity-90 whitespace-nowrap">
          {overlay.deltaLabel}
        </Text>
      )}
    </div>
  )
}
