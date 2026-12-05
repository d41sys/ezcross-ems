import * as React from 'react'
import type { ReactNode } from 'react'
import { FolderOpen, RotateCcw } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { IconTile } from './icon-tile'
import { Text } from './text'

export interface EmptyStateProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
  /** Short statement of what is missing. */
  title?: ReactNode
  /** One sentence on why, or what to do next. */
  description?: ReactNode
  /** Lucide icon rendered in an IconTile. Defaults to a folder; pass `null` to hide. */
  icon?: ReactNode
  /** Primary call-to-action (usually a Button). */
  action?: ReactNode
  /** Secondary call-to-action rendered after the primary one. */
  secondaryAction?: ReactNode
  /** Renders a ghost "reset" button — for filtered lists that came back empty. */
  onReset?: () => void
  /** Label for the reset button. */
  resetLabel?: string
  /** `compact` for table cells, side panels and cards; `default` for page sections. */
  size?: 'compact' | 'default'
  /** `dashed` wraps the state in a dashed hairline container (drop zones, empty canvases). */
  variant?: 'plain' | 'dashed'
  children?: ReactNode
}

const sizeClasses: Record<NonNullable<EmptyStateProps['size']>, { root: string; tile: 'sm' | 'md' }> = {
  compact: { root: 'gap-2 px-4 py-6', tile: 'sm' },
  default: { root: 'gap-3 px-6 py-10', tile: 'md' },
}

const variantClasses: Record<NonNullable<EmptyStateProps['variant']>, string> = {
  plain: '',
  dashed: 'rounded-lg border border-dashed border-(--border-default) bg-(--surface-light-gray)',
}

export function EmptyState({
  title,
  description,
  icon,
  action,
  secondaryAction,
  onReset,
  resetLabel = 'Reset filters',
  size = 'default',
  variant = 'plain',
  className,
  children,
  ...props
}: EmptyStateProps) {
  const config = sizeClasses[size]
  const hasActions = Boolean(action || secondaryAction || onReset)

  return (
    <div
      role="status"
      data-slot="empty-state"
      className={cn('flex flex-col items-center justify-center text-center', config.root, variantClasses[variant], className)}
      {...props}
    >
      {icon !== null && (
        <IconTile size={config.tile} className="mb-1">
          {icon ?? <FolderOpen />}
        </IconTile>
      )}

      {(title || description) && (
        <div className="flex max-w-sm flex-col items-center gap-1">
          {title && <Text as="h3" className="text-sm font-medium text-(--text-default) text-balance">{title}</Text>}
          {description && <Text as="p" className="text-sm text-(--text-soft) text-pretty">{description}</Text>}
        </div>
      )}

      {children}

      {hasActions && (
        <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
          {action}
          {secondaryAction}
          {onReset && (
            <Button type="button" variant="ghost" size="sm" onClick={onReset}>
              <RotateCcw className="size-3.5" aria-hidden="true" />
              {resetLabel}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
