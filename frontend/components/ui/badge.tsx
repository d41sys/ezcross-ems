'use client'

import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { X, type LucideIcon } from 'lucide-react'

import { cn } from '@/lib/utils'
import { Button } from './button'
import { Spinner } from './spinner'
import { Text, type TextSize } from './text'

const badgeVariants = cva(
  'inline-flex items-center border font-medium select-none transition-[background-color,border-color,color,transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
  {
    variants: {
      variant: {
        neutral:
          'border-(--border-default) bg-(--surface-default) text-(--text-soft)',
        outline:
          'border-(--border-default) bg-transparent text-(--text-default)',
        brand:
          'border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)',
        success:
          'border-(--success-border) bg-(--success-surface) text-(--success-foreground)',
        warning:
          'border-(--warning-border) bg-(--warning-surface) text-(--warning-foreground)',
        danger:
          'border-(--danger-border) bg-(--danger-surface) text-(--danger-foreground)',
        info:
          'border-(--info-border) bg-(--info-surface) text-(--info-foreground)',
        solid:
          'border-transparent bg-(--interactive-primary-bg) text-(--interactive-primary-text)',
        // Text share of each tone is the most that keeps 11px text at 4.5:1 or more on its fill (light theme, on white):
        // blue 72% (5.0:1), yellow 50% (4.67:1), violet 82% (4.75:1), orange 66% (4.59:1). At 82% blue was 4.24, yellow 2.22, orange 3.39.
        electric_demand:
          'border-[color:color-mix(in_srgb,var(--status-blue)_28%,transparent)] bg-[color:color-mix(in_srgb,var(--status-blue)_12%,var(--surface-default))] text-[color:color-mix(in_srgb,var(--status-blue)_72%,var(--text-default))]',
        pv_generation:
          'border-[color:color-mix(in_srgb,var(--status-yellow)_28%,transparent)] bg-[color:color-mix(in_srgb,var(--status-yellow)_12%,var(--surface-default))] text-[color:color-mix(in_srgb,var(--status-yellow)_50%,var(--text-default))]',
        market_price:
          'border-[color:color-mix(in_srgb,var(--status-violet)_28%,transparent)] bg-[color:color-mix(in_srgb,var(--status-violet)_12%,var(--surface-default))] text-[color:color-mix(in_srgb,var(--status-violet)_82%,var(--text-default))]',
        heat_demand:
          'border-[color:color-mix(in_srgb,var(--status-orange)_28%,transparent)] bg-[color:color-mix(in_srgb,var(--status-orange)_12%,var(--surface-default))] text-[color:color-mix(in_srgb,var(--status-orange)_66%,var(--text-default))]',
      },
      shape: {
        pill: 'rounded-full',
        rounded: 'rounded-(--radius-xs)',
      },
      size: {
        xs: 'gap-1 px-1.5 py-0.5 text-2xs',
        sm: 'gap-1.5 px-2 py-0.5 text-xs',
        md: 'gap-1.5 px-2.5 py-0.5 text-xs',
        lg: 'gap-2 px-3 py-1 text-sm',
      },
    },
    defaultVariants: {
      variant: 'neutral',
      shape: 'pill',
      size: 'md',
    },
  },
)

type BadgeVariant = NonNullable<VariantProps<typeof badgeVariants>['variant']>
type BadgeShape = NonNullable<VariantProps<typeof badgeVariants>['shape']>
type BadgeSize = NonNullable<VariantProps<typeof badgeVariants>['size']>

const dotColorMap: Record<BadgeVariant, string> = {
  neutral: 'bg-(--text-soft)',
  outline: 'bg-(--text-soft)',
  brand: 'bg-(--interactive-primary-bg)',
  success: 'bg-(--success-solid)',
  warning: 'bg-(--warning-solid)',
  danger: 'bg-(--danger-solid)',
  info: 'bg-(--info-solid)',
  solid: 'bg-(--interactive-primary-text)',
  electric_demand: 'bg-(--status-blue)',
  pv_generation: 'bg-(--status-yellow)',
  market_price: 'bg-(--status-violet)',
  heat_demand: 'bg-(--status-orange)',
}

/** Lifecycle statuses with a fixed tone and default label (`<Badge status="running" />`). */
export type BadgeStatus =
  | 'draft'
  | 'published'
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'paused'
  | 'cancelled'
  | 'warning'
  | 'pending'

const STATUS_CONFIG: Record<BadgeStatus, { variant: BadgeVariant; label: string }> = {
  draft: { variant: 'neutral', label: 'Draft' },
  published: { variant: 'success', label: 'Published' },
  queued: { variant: 'info', label: 'Queued' },
  running: { variant: 'brand', label: 'Running' },
  completed: { variant: 'success', label: 'Completed' },
  failed: { variant: 'danger', label: 'Failed' },
  paused: { variant: 'warning', label: 'Paused' },
  cancelled: { variant: 'neutral', label: 'Cancelled' },
  warning: { variant: 'warning', label: 'Warning' },
  pending: { variant: 'info', label: 'Pending' },
}

/** API spellings that mean one of the canonical statuses. */
const STATUS_ALIASES: Record<string, BadgeStatus> = {
  in_progress: 'running',
  'in progress': 'running',
  error: 'failed',
  not_run: 'queued',
  'not run': 'queued',
  waiting: 'queued',
  active: 'completed',
  success: 'completed',
  done: 'completed',
  idle: 'draft',
  inactive: 'draft',
}

/** Non-lifecycle states that still map to a tone (data freshness, solver result). */
const EXTRA_STATUS_VARIANTS: Record<string, BadgeVariant> = {
  fresh: 'success',
  stale: 'warning',
  scheduled: 'brand',
  profiled: 'success',
  optimal: 'success',
  feasible: 'info',
  infeasible: 'danger',
  fallback: 'neutral',
}

function normalizeStatus(raw: string): BadgeStatus | null {
  const s = raw.trim().toLowerCase()
  if (s in STATUS_CONFIG) return s as BadgeStatus
  return STATUS_ALIASES[s] ?? null
}

/** Tone for any API status string (unknown → neutral). Prefer `<Badge status>` when rendering. */
function statusToBadgeVariant(status: string): BadgeVariant {
  const canonical = normalizeStatus(status)
  if (canonical) return STATUS_CONFIG[canonical].variant
  return EXTRA_STATUS_VARIANTS[status.trim().toLowerCase()] ?? 'neutral'
}

function statusLabel(status: string): string {
  const canonical = normalizeStatus(status)
  if (canonical) return STATUS_CONFIG[canonical].label
  const s = status.trim().replace(/_/g, ' ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

interface BadgeProps
  extends Omit<React.HTMLAttributes<HTMLSpanElement>, 'size'>,
    Omit<VariantProps<typeof badgeVariants>, 'variant'> {
  variant?: BadgeVariant
  /**
   * Lifecycle status (canonical or an API alias such as `in_progress`). Sets the tone, a dot
   * (a spinner while running) and the default label; `variant`/children override them.
   */
  status?: BadgeStatus | (string & {})
  dot?: boolean
  /** Lucide icon component or any rendered node, shown before the label. */
  icon?: LucideIcon | React.ComponentType<{ className?: string }> | React.ReactNode
  /** BU-style mono meta chip (e.g. `TIER 0`). */
  mono?: boolean
  /** Renders a trailing remove button. */
  onRemove?: () => void
  /** Accessible name of the remove button; defaults to `Remove <label>`. */
  removeLabel?: string
  disabled?: boolean
}

const iconSizeClass: Record<BadgeSize, string> = {
  xs: 'size-2.5',
  sm: 'size-3',
  md: 'size-3.5',
  lg: 'size-4',
}

const badgeTextSize: Record<BadgeSize, TextSize> = {
  xs: '2xs',
  sm: 'xs',
  md: 'xs',
  lg: 'sm',
}

const Badge = React.forwardRef<HTMLSpanElement, BadgeProps>(
  (
    {
      className,
      variant: variantProp,
      status,
      shape = 'pill',
      size = 'md',
      dot: dotProp,
      icon: iconProp,
      mono = false,
      onRemove,
      removeLabel,
      disabled,
      children,
      onClick,
      ...props
    },
    ref,
  ) => {
    const resolvedSize: BadgeSize = size ?? 'md'
    const running = status != null && normalizeStatus(status) === 'running'
    const variant: BadgeVariant = variantProp ?? (status != null ? statusToBadgeVariant(status) : 'neutral')
    const dot = dotProp ?? (status != null && !running)
    const icon =
      iconProp ??
      (running ? (
        <Spinner variant="ring" size="xs" className={cn('shrink-0 text-current', iconSizeClass[resolvedSize])} ariaLabel="Running" />
      ) : undefined)
    if (status != null && children == null) children = statusLabel(status)
    // Lucide icons are forwardRef exotic objects, not plain functions.
    const isComponent =
      typeof icon === 'function' ||
      (typeof icon === 'object' && icon !== null && !React.isValidElement(icon) && '$$typeof' in icon)
    const IconComponent = isComponent
      ? (icon as React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>)
      : null

    return (
      <span
        ref={ref}
        data-slot="badge"
        aria-disabled={disabled ? true : undefined}
        onClick={disabled ? undefined : onClick}
        className={cn(
          badgeVariants({ variant, shape, size: resolvedSize }),
          mono && 'text-eyebrow-sm',
          disabled && 'pointer-events-none opacity-50',
          className,
        )}
        {...props}
      >
        {dot ? (
          <span
            className={cn('inline-block size-1.5 shrink-0 rounded-full', resolvedSize === 'xs' ? 'mr-0.5' : 'mr-1', dotColorMap[variant])}
            aria-hidden="true"
          />
        ) : null}
        {IconComponent ? (
          <IconComponent className={cn('shrink-0', iconSizeClass[resolvedSize])} aria-hidden={true} />
        ) : icon ? (
          <span className="inline-flex shrink-0 items-center justify-center">{icon as React.ReactNode}</span>
        ) : null}
        {children != null && (
          <Text as="span" size={badgeTextSize[resolvedSize]} className="font-inherit leading-none">
            {children}
          </Text>
        )}
        {onRemove ? (
          <Button
            variant="bare"
            size="bare"
            type="button"
            aria-label={removeLabel ?? (typeof children === 'string' ? `Remove ${children}` : 'Remove')}
            onClick={(e) => {
              e.stopPropagation()
              onRemove()
            }}
            className="-mr-1 ml-0.5 inline-flex size-3.5 items-center justify-center rounded-full p-0 gap-0 opacity-60 transition-opacity hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:scale-100 [&_svg]:size-2.5"
          >
            <X className="size-2.5 stroke-[2.5]" aria-hidden="true" />
          </Button>
        ) : null}
      </span>
    )
  },
)

Badge.displayName = 'Badge'

function BadgeGroup({
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn('flex flex-wrap items-center gap-1.5', className)}
      role="group"
      {...props}
    >
      {children}
    </div>
  )
}

BadgeGroup.displayName = 'BadgeGroup'

export {
  Badge,
  badgeVariants,
  BadgeGroup,
  statusToBadgeVariant,
}
export type { BadgeProps, BadgeVariant, BadgeShape, BadgeSize }
