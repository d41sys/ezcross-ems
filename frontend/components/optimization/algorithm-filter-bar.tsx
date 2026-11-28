'use client'

import { type ReactNode } from 'react'
import { Badge, Button, FieldLabel, Toolbar } from '@/components/ui'
import { cn } from '@/lib/utils'

interface FilterChip {
  id: string
  label: string
  value: string | number | boolean
  onRemove: () => void
}

export interface AlgorithmFilterBarProps {
  filters: FilterChip[]
  onClearAll?: () => void
  className?: string
  children?: ReactNode
}

/**
 * AlgorithmFilterBar - Synchronized filter state display with clear actions.
 * Shows active filters as removable chips with "Clear all" option.
 * Built on canonical DS Toolbar component.
 */
export function AlgorithmFilterBar({
  filters,
  onClearAll,
  className,
  children,
}: AlgorithmFilterBarProps) {
  if (filters.length === 0 && !children) {
    return null
  }

  return (
    <Toolbar
      className={cn(
        'rounded-lg border border-(--border-default) p-3',
        className
      )}
    >
      {children}

      {filters.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {filters.map((filter) => (
              <Badge
                key={filter.id}
                variant="neutral"
                onRemove={filter.onRemove}
                removeLabel={`Remove ${filter.label} filter`}
                aria-label={`${filter.label} filter: ${String(filter.value)}`}
              >
                {filter.label}: {String(filter.value)}
              </Badge>
            ))}
          </div>

          {onClearAll && filters.length > 1 && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onClearAll}
              className="ml-auto shrink-0"
            >
              Clear all
            </Button>
          )}
        </>
      )}
    </Toolbar>
  )
}

/**
 * FilterSection - Groups related filter controls.
 */
export interface FilterSectionProps {
  label: string
  children: ReactNode
  className?: string
}

export function FilterSection({ label, children, className }: FilterSectionProps) {
  return (
    <div className={cn('flex flex-col gap-2', className)}>
      <FieldLabel className="text-eyebrow text-(--text-muted)">
        {label}
      </FieldLabel>
      {children}
    </div>
  )
}
