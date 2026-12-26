'use client'

import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { AlertCircle, AlertTriangle, CheckCircle, Info, X } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Text } from './text'

const alertVariants = cva(
  'relative flex w-full items-center gap-3 border transition-colors',
  {
    variants: {
      variant: {
        neutral:
          'bg-(--surface-subtle) border-(--border-subtle) text-(--text-default) [&>svg]:text-(--text-muted)',
        info:
          'bg-(--info-surface) border-(--info-border) text-(--info-foreground) [&>svg]:text-(--info-solid)',
        success:
          'bg-(--success-surface) border-(--success-border) text-(--success-foreground) [&>svg]:text-(--success-solid)',
        warning:
          'bg-(--warning-surface) border-(--warning-border) text-(--warning-foreground) [&>svg]:text-(--warning-solid)',
        danger:
          'bg-(--danger-surface) border-(--danger-border) text-(--danger-foreground) [&>svg]:text-(--danger-solid)',
      },
      size: {
        default: 'rounded-lg px-3 py-2.5 text-sm [&>svg]:size-4',
        compact: 'rounded-md px-2.5 py-2 text-xs [&>svg]:size-3.5',
      },
    },
    defaultVariants: {
      variant: 'neutral',
      size: 'default',
    },
  }
)

const VARIANT_ICONS = {
  neutral: Info,
  info: Info,
  success: CheckCircle,
  warning: AlertTriangle,
  danger: AlertCircle,
} as const

export interface AlertProps
  extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'>,
    VariantProps<typeof alertVariants> {
  title?: React.ReactNode
  description?: React.ReactNode
  /** Replaces the variant icon; pass `null` to hide it. */
  icon?: React.ReactNode
  action?: React.ReactNode
  dismissible?: boolean
  onDismiss?: () => void
}

const Alert = React.forwardRef<HTMLDivElement, AlertProps>(
  (
    {
      className,
      variant,
      size,
      title,
      description,
      icon,
      action,
      dismissible = false,
      onDismiss,
      children,
      ...props
    },
    ref
  ) => {
    const [dismissed, setDismissed] = React.useState(false)

    if (dismissed) return null

    const IconComponent = VARIANT_ICONS[variant ?? 'neutral']

    const handleDismiss = () => {
      setDismissed(true)
      onDismiss?.()
    }

    return (
      <div
        ref={ref}
        role="alert"
        data-slot="alert"
        className={cn(alertVariants({ variant, size }), className)}
        {...props}
      >
        {icon !== undefined ? (
          icon && <span className="shrink-0 flex items-center">{icon}</span>
        ) : (
          <IconComponent className="shrink-0" aria-hidden="true" />
        )}

        {/* The words keep a readable width: with no room beside them, the action goes under them. */}
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1.5">
          <div className="min-w-0 flex-[1_1_14rem]">
            {title && (
              <div className="font-semibold leading-5 text-(--text-default) mb-0.5">
                {title}
              </div>
            )}
            {description && (
              <div className="leading-relaxed">
                {description}
              </div>
            )}
            {children}
          </div>

          {action && (
            // Actions read as text in the alert colour: no border or fill, a touch bolder on hover.
            <div
              data-slot="alert-action"
              className={cn(
                'max-w-full',
                '[&_[data-slot=button]]:h-auto [&_[data-slot=button]]:border-0 [&_[data-slot=button]]:bg-transparent [&_[data-slot=button]]:px-1 [&_[data-slot=button]]:py-0.5 [&_[data-slot=button]]:font-medium [&_[data-slot=button]]:text-current [&_[data-slot=button]]:shadow-none [&_[data-slot=button]]:transition-[text-shadow]',
                '[&_[data-slot=button]:hover]:bg-transparent [&_[data-slot=button]:hover]:[text-shadow:0_0_0.5px_currentColor] [&_[data-slot=button]:hover]:text-current [&_[data-slot=button]:active]:scale-100'
              )}
            >
              {action}
            </div>
          )}
        </div>

        {dismissible && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={handleDismiss}
            aria-label="Dismiss notification"
            className="-mr-0.5 ml-auto size-6 shrink-0 rounded-full text-current opacity-70 hover:bg-current/10 hover:opacity-100"
          >
            <X className="size-3.5" aria-hidden="true" />
          </Button>
        )}
      </div>
    )
  }
)
Alert.displayName = 'Alert'

const AlertTitle = React.forwardRef<
  HTMLHeadingElement,
  React.HTMLAttributes<HTMLHeadingElement>
>(({ className, ...props }, ref) => (
  <Text
    as="h5"
    ref={ref as React.Ref<HTMLElement>}
    data-slot="alert-title"
    className={cn('mb-1 font-semibold leading-5 tracking-tight', className)}
    {...props}
  />
))
AlertTitle.displayName = 'AlertTitle'

const AlertDescription = React.forwardRef<
  HTMLParagraphElement,
  React.HTMLAttributes<HTMLParagraphElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    data-slot="alert-description"
    className={cn('text-sm [&_p]:leading-relaxed', className)}
    {...props}
  />
))
AlertDescription.displayName = 'AlertDescription'

export { Alert, AlertTitle, AlertDescription, alertVariants }
