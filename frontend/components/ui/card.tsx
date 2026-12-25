'use client'

import * as React from 'react'
import { ArrowUpRight, Check, ChevronRight, AlertTriangle, RefreshCw } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Skeleton } from './skeleton'
import { Spinner } from './spinner'
import { Text } from './text'

export type CardSurface = 'default' | 'subtle'
export type CardElevation = 'none' | 'sm' | 'md' | 'lg'
export type CardRounded = 'sm' | 'md' | 'lg' | 'xl' | '2xl'

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  /**
   * Rendered element. `section` / `article` make the card a landmark labelled
   * by its CardTitle (aria-labelledby is wired automatically).
   */
  as?: 'div' | 'section' | 'article'
  /** Surface background variant */
  surface?: CardSurface
  /** Elevation shadow */
  elevation?: CardElevation
  /** Opt-in shadow prop. True defaults to 'sm'. */
  shadow?: boolean | CardElevation
  /** Corner radius */
  rounded?: CardRounded
  /** Interactive cards show border highlight, hover animation, and cursor pointer. */
  interactive?: boolean
  /** Selectable card: green tint and check badge, no border (no radio/checkbox dot). */
  selectable?: boolean
  /** `single` exposes the card as a radio, `multiple` as a checkbox. */
  selectionMode?: 'single' | 'multiple'
  /** Whether the selectable card is currently selected */
  selected?: boolean
  /** Show an interactive animated arrow in the card (translates on hover/focus) */
  arrow?: boolean | 'up-right' | 'right'
  /** Async loading state: renders Skeleton rows or a spinner instead of blank box */
  loading?: boolean
  /** Loading text or component (default "Loading…") */
  loadingLabel?: React.ReactNode
  /** Error state: renders an inline alert row with optional retry */
  error?: React.ReactNode | string | null
  /** Callback when retry is clicked in error state */
  onRetry?: () => void
  /** Empty state: renders a compact message when no data is available */
  empty?: boolean | React.ReactNode
}

const surfaceClassMap: Record<CardSurface, string> = {
  default: 'bg-(--surface-bg)',
  subtle: 'bg-(--surface-subtle)',
}

const elevationClassMap: Record<CardElevation, string> = {
  none: 'shadow-none',
  sm: 'shadow-float',
  md: 'shadow-float',
  lg: 'shadow-float',
}

const roundedClassMap: Record<CardRounded, string> = {
  sm: 'rounded-[var(--radius-sm)]',
  md: 'rounded-[var(--radius-md)]',
  lg: 'rounded-[var(--radius-lg)]',
  xl: 'rounded-xl',
  '2xl': 'rounded-[var(--radius-2xl)]',
}

const CardTitleIdContext = React.createContext<string | undefined>(undefined)

const Card = React.forwardRef<HTMLDivElement, CardProps>(
  (
    {
      as: Component = 'div',
      className,
      surface = 'default',
      elevation = 'none',
      shadow,
      rounded = 'xl',
      interactive = false,
      selectable = false,
      selected = false,
      selectionMode = 'single',
      arrow,
      loading = false,
      loadingLabel = 'Loading…',
      error = null,
      onRetry,
      empty = false,
      children,
      tabIndex,
      role,
      ...props
    },
    ref,
  ) => {
    const generatedTitleId = React.useId()
    const titleId = Component === 'div' ? undefined : generatedTitleId
    const resolvedElevation =
      shadow === true ? 'sm' : typeof shadow === 'string' ? shadow : elevation

    const isClickable = interactive || selectable || Boolean(props.onClick)
    const resolvedRole =
      role ?? (selectable ? (selectionMode === 'multiple' ? 'checkbox' : 'radio') : props.onClick ? 'button' : undefined)
    const resolvedTabIndex = tabIndex ?? (isClickable ? 0 : undefined)

    // A div with an interactive role needs button-like keyboard activation.
    const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
      props.onKeyDown?.(event)
      if (event.defaultPrevented || !isClickable || event.target !== event.currentTarget) return
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        event.currentTarget.click()
      }
    }

    return (
      <CardTitleIdContext.Provider value={titleId}>
      <Component
        ref={ref}
        aria-labelledby={titleId}
        role={resolvedRole}
        tabIndex={resolvedTabIndex}
        aria-checked={selectable ? selected : undefined}
        data-slot="card"
        data-interactive={isClickable ? '' : undefined}
        data-selected={selected ? '' : undefined}
        className={cn(
          'group/card relative isolate overflow-hidden border transition-[border-color,background-color,box-shadow] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
          roundedClassMap[rounded],
          elevationClassMap[resolvedElevation],
          surfaceClassMap[surface],
          // Default border & direct CardStat padding guard (prevents 0px border collision when CardStat is placed directly inside Card)
          'border-(--border-default) [&>[data-slot=card-stat]]:p-4',
          // Interactive styling
          isClickable &&
            'cursor-pointer hover:border-(--border-strong) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
          // Selectable styling: green tint and check badge; no border on selected states
          selectable &&
            selected &&
            'border-transparent bg-(--interactive-selected-bg) hover:border-transparent',
          className,
        )}
        {...props}
        onKeyDown={handleKeyDown}
      >
        {/* Selected check badge top-right */}
        {selectable && selected && (
          <span
            aria-hidden="true"
            data-slot="card-check"
            className="absolute top-3.5 right-3.5 flex size-5 items-center justify-center rounded-full bg-(--interactive-primary-bg) text-(--interactive-primary-text) animate-in zoom-in-75 duration-150 motion-reduce:animate-none"
          >
            <Check className="size-3.5 stroke-[2.5]" />
          </span>
        )}

        {/* Interactive animated arrow */}
        {arrow && (
          <span
            aria-hidden="true"
            data-slot="card-arrow"
            className="absolute top-4 right-4 flex size-6 items-center justify-center text-(--text-muted) transition-[color,transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] group-hover/card:text-(--text-default) group-hover/card:translate-x-0.5 group-hover/card:-translate-y-0.5 group-focus-visible/card:text-(--text-default) group-focus-visible/card:translate-x-0.5 group-focus-visible/card:-translate-y-0.5 motion-reduce:group-hover/card:transform-none"
          >
            {arrow === 'right' ? (
              <ChevronRight className="size-4" />
            ) : (
              <ArrowUpRight className="size-4" />
            )}
          </span>
        )}

        {/* States replace the body; a CardHeader child stays so the card keeps its identity. */}
        {(loading || error || empty) &&
          React.Children.toArray(children).filter(
            (child) => React.isValidElement(child) && child.type === CardHeader,
          )}
        {loading ? (
          <div className="flex flex-col gap-3 p-5" role="status" aria-label={typeof loadingLabel === 'string' ? loadingLabel : 'Loading'}>
            <div className="flex items-center gap-2 text-xs text-(--text-muted)">
              <Spinner size="sm" aria-hidden="true" />
              <Text as="span">{loadingLabel}</Text>
            </div>
            <Skeleton className="h-5 w-2/5" />
            <Skeleton className="h-4 w-4/5" />
            <Skeleton className="h-20 w-full" />
          </div>
        ) : error ? (
          /* Error state: inline alert row with optional retry */
          <div className="p-5" role="alert">
            <div className="flex items-center justify-between gap-3 rounded-md border border-(--danger-border) bg-(--danger-surface) p-3.5 text-sm text-(--danger-foreground)">
              <div className="flex min-w-0 flex-1 items-center gap-2.5">
                <AlertTriangle className="size-4 shrink-0 text-(--danger-foreground)" aria-hidden="true" />
                <div className="min-w-0 flex-1 font-medium leading-relaxed">{error}</div>
              </div>
              {onRetry && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={onRetry}
                  className="shrink-0 h-8 gap-1.5 border-(--danger-border) hover:bg-(--danger-surface)"
                >
                  <RefreshCw className="size-3.5" aria-hidden="true" />
                  <Text as="span">Retry</Text>
                </Button>
              )}
            </div>
          </div>
        ) : empty ? (
          <div className="flex flex-col items-center justify-center p-6 text-center text-sm text-(--text-muted)">
            {typeof empty === 'boolean' ? 'No data available' : empty}
          </div>
        ) : (
          children
        )}
      </Component>
      </CardTitleIdContext.Provider>
    )
  },
)
Card.displayName = 'Card'

export interface CardHeaderProps extends React.HTMLAttributes<HTMLDivElement> {
  action?: React.ReactNode
}

const CardHeader = React.forwardRef<HTMLDivElement, CardHeaderProps>(
  ({ className, action, children, ...props }, ref) => (
    // Narrow cards: the action drops below the title instead of squeezing it into a one-word column.
    <div
      ref={ref}
      data-slot="card-header"
      className={cn('flex flex-wrap items-start justify-between gap-x-4 gap-y-3 p-5', className)}
      {...props}
    >
      <div className="flex min-w-0 flex-[1_1_14rem] flex-col gap-1">{children}</div>
      {action && <div className="max-w-full [&>div:not([data-slot=toggle-group])]:flex-wrap">{action}</div>}
    </div>
  ),
)
CardHeader.displayName = 'CardHeader'

const CardTitle = React.forwardRef<HTMLHeadingElement, React.HTMLAttributes<HTMLHeadingElement>>(
  ({ className, id, ...props }, ref) => {
    const cardTitleId = React.useContext(CardTitleIdContext)
    return (
      <Text
        as="h3"
        ref={ref as React.Ref<HTMLElement>}
        id={id ?? cardTitleId}
        data-slot="card-title"
        className={cn('text-base font-semibold leading-snug tracking-tight text-(--text-default)', className)}
        {...props}
      />
    )
  },
)
CardTitle.displayName = 'CardTitle'

const CardDescription = React.forwardRef<HTMLParagraphElement, React.HTMLAttributes<HTMLParagraphElement>>(
  ({ className, ...props }, ref) => (
    <Text
      as="p"
      ref={ref as React.Ref<HTMLElement>}
      data-slot="card-description"
      className={cn('text-sm leading-relaxed text-(--text-soft)', className)}
      {...props}
    />
  ),
)
CardDescription.displayName = 'CardDescription'

const CardEyebrow = React.forwardRef<HTMLParagraphElement, React.HTMLAttributes<HTMLParagraphElement>>(
  ({ className, ...props }, ref) => (
    <Text
      as="p"
      ref={ref as React.Ref<HTMLElement>}
      data-slot="card-eyebrow"
      className={cn('text-eyebrow text-(--text-muted)', className)}
      {...props}
    />
  ),
)
CardEyebrow.displayName = 'CardEyebrow'

const CardAction = React.forwardRef<HTMLDivElement, React.HTMLAttributes<HTMLDivElement>>(
  ({ className, ...props }, ref) => (
    <div
      ref={ref}
      data-slot="card-action"
      className={cn('ml-auto flex items-center gap-2 shrink-0', className)}
      {...props}
    />
  ),
)
CardAction.displayName = 'CardAction'

const CardContent = React.forwardRef<HTMLDivElement, React.HTMLAttributes<HTMLDivElement>>(
  ({ className, ...props }, ref) => (
    <div
      ref={ref}
      data-slot="card-content"
      className={cn('p-5 pt-0', className)}
      {...props}
    />
  ),
)
CardContent.displayName = 'CardContent'

const CardFooter = React.forwardRef<HTMLDivElement, React.HTMLAttributes<HTMLDivElement>>(
  ({ className, ...props }, ref) => (
    <div
      ref={ref}
      data-slot="card-footer"
      className={cn('flex items-center p-5 pt-0', className)}
      {...props}
    />
  ),
)
CardFooter.displayName = 'CardFooter'

export type CardStatTone =
  | 'default'
  | 'brand'
  | 'success'
  | 'warning'
  | 'danger'
  | 'blue'
  | 'yellow'
  | 'violet'

export interface CardStatProps extends React.HTMLAttributes<HTMLDivElement> {
  label: React.ReactNode
  value: React.ReactNode
  unit?: React.ReactNode
  sublabel?: React.ReactNode
  delta?: number | string
  trend?: string
  tone?: CardStatTone
  icon?: React.ReactNode
}

/** Tone is a small square before the label; the figure itself stays in ink. */
const toneMarkClasses: Record<CardStatTone, string> = {
  default: '',
  brand: 'bg-(--interactive-primary-bg)',
  success: 'bg-(--success-foreground)',
  warning: 'bg-(--warning-foreground)',
  danger: 'bg-(--danger-foreground)',
  blue: 'bg-(--status-blue)',
  yellow: 'bg-(--status-yellow)',
  violet: 'bg-(--status-violet)',
}

const CardStat = React.forwardRef<HTMLDivElement, CardStatProps>(
  (
    {
      label,
      value,
      unit,
      sublabel,
      delta,
      trend,
      tone = 'default',
      icon,
      className,
      ...props
    },
    ref,
  ) => {
    return (
      <div
        ref={ref}
        data-slot="card-stat"
        className={cn('flex flex-col gap-1', className)}
        {...props}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex min-w-0 items-center gap-1.5">
            {tone !== 'default' && (
              <span className={cn('size-1.5 shrink-0 rounded-full', toneMarkClasses[tone])} aria-hidden="true" />
            )}
            <Text as="span" size="xs" weight="medium" tone="soft" className="truncate">{label}</Text>
          </span>
          {icon && (
            <span
              className="flex size-6 shrink-0 items-center justify-center rounded-[6px] border border-(--border-subtle) bg-(--surface-subtle) text-(--text-muted) [&_svg]:size-3.5"
              aria-hidden="true"
            >
              {icon}
            </span>
          )}
        </div>

        <div className="flex items-baseline gap-1.5">
          <Text as="span" className="text-xl font-semibold tracking-tight tabular-nums text-(--text-default)">
            {value}
          </Text>
          {unit && (
            <Text as="span" className="text-xs font-normal tabular-nums text-(--text-muted)">
              {unit}
            </Text>
          )}
        </div>

        {(sublabel || delta != null || trend) && (
          <div className="flex items-center gap-2 text-[11px] text-(--text-muted)">
            {delta != null && (
              <Text
                as="span"
                mono
                className={cn(
                  'text-numeric font-medium',
                  typeof delta === 'number'
                    ? delta > 0
                      ? 'text-(--success-foreground)'
                      : delta < 0
                        ? 'text-(--danger-foreground)'
                        : 'text-(--text-muted)'
                    : 'text-(--accent-text)',
                )}
              >
                {typeof delta === 'number' && delta > 0 ? `+${delta}%` : typeof delta === 'number' ? `${delta}%` : delta}
              </Text>
            )}
            {trend && <Text as="span" mono className="text-numeric font-medium">{trend}</Text>}
            {sublabel && <Text as="span" className="truncate">{sublabel}</Text>}
          </div>
        )}
      </div>
    )
  },
)
CardStat.displayName = 'CardStat'

export {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardEyebrow,
  CardAction,
  CardContent,
  CardFooter,
  CardStat,
}
