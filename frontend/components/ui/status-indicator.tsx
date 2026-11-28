import * as React from 'react'
import { cn } from '@/lib/utils'
import { Text, type TextSize } from './text'

type StatusColor =
  | 'blue'
  | 'indigo'
  | 'violet'
  | 'magenta'
  | 'pink'
  | 'red'
  | 'orange'
  | 'yellow'
  | 'moss'
  | 'green'
  | 'emerald'
  | 'aqua'
  | 'cyan'
  | 'gray'

interface StatusIndicatorProps extends React.HTMLAttributes<HTMLDivElement> {
  size?: 's' | 'm' | 'l'
  color: StatusColor
  label?: React.ReactNode
  ariaLabel?: string
  interactive?: boolean
}

const colorMap: Record<StatusColor, string> = {
  blue: 'bg-(--status-blue) ring-[color:color-mix(in_srgb,var(--status-blue)_20%,transparent)]',
  indigo: 'bg-(--status-indigo) ring-[color:color-mix(in_srgb,var(--status-indigo)_20%,transparent)]',
  violet: 'bg-(--status-violet) ring-[color:color-mix(in_srgb,var(--status-violet)_20%,transparent)]',
  magenta: 'bg-(--status-magenta) ring-[color:color-mix(in_srgb,var(--status-magenta)_20%,transparent)]',
  pink: 'bg-(--status-pink) ring-[color:color-mix(in_srgb,var(--status-pink)_20%,transparent)]',
  red: 'bg-(--status-red) ring-[color:color-mix(in_srgb,var(--status-red)_20%,transparent)]',
  orange: 'bg-(--status-orange) ring-[color:color-mix(in_srgb,var(--status-orange)_20%,transparent)]',
  yellow: 'bg-(--status-yellow) ring-[color:color-mix(in_srgb,var(--status-yellow)_20%,transparent)]',
  moss: 'bg-(--status-moss) ring-[color:color-mix(in_srgb,var(--status-moss)_20%,transparent)]',
  green: 'bg-(--status-green) ring-[color:color-mix(in_srgb,var(--status-green)_20%,transparent)]',
  emerald: 'bg-(--status-emerald) ring-[color:color-mix(in_srgb,var(--status-emerald)_20%,transparent)]',
  aqua: 'bg-(--status-aqua) ring-[color:color-mix(in_srgb,var(--status-aqua)_20%,transparent)]',
  cyan: 'bg-(--status-cyan) ring-[color:color-mix(in_srgb,var(--status-cyan)_20%,transparent)]',
  gray: 'bg-(--status-gray) ring-[color:color-mix(in_srgb,var(--status-gray)_20%,transparent)]',
}

const dotSizeMap: Record<NonNullable<StatusIndicatorProps['size']>, string> = {
  s: 'size-2',
  m: 'size-2.5',
  l: 'size-3',
}

const textSizeMap: Record<NonNullable<StatusIndicatorProps['size']>, string> = {
  s: 'text-2xs',
  m: 'text-xs',
  l: 'text-sm',
}

const textPropsSizeMap: Record<NonNullable<StatusIndicatorProps['size']>, TextSize> = {
  s: '2xs',
  m: 'xs',
  l: 'sm',
}

const StatusIndicator = React.forwardRef<HTMLDivElement, StatusIndicatorProps>(
  (
    {
      size = 'm',
      color,
      label,
      ariaLabel,
      interactive,
      className,
      children,
      onClick,
      ...rest
    },
    ref,
  ) => {
    const isClickable = interactive ?? Boolean(onClick)
    const displayContent = label ?? children

    const dotElement = (
      <span
        aria-hidden={displayContent != null ? 'true' : undefined}
        className={cn(
          'inline-flex shrink-0 items-center justify-center rounded-full ring-4',
          dotSizeMap[size],
          colorMap[color],
        )}
      />
    )

    if (displayContent != null) {
      return (
        <div
          ref={ref}
          role={isClickable ? 'button' : 'status'}
          tabIndex={isClickable ? 0 : undefined}
          aria-label={ariaLabel ?? `${color} status`}
          onClick={onClick}
          onKeyDown={
            isClickable && onClick
              ? (e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onClick(e as unknown as React.MouseEvent<HTMLDivElement>)
                  }
                }
              : undefined
          }
          className={cn(
            'inline-flex items-center gap-1.5 font-medium text-(--text-default)',
            textSizeMap[size],
            isClickable &&
              'cursor-pointer select-none rounded-(--radius-xs) px-1 py-0.5 active:scale-[0.96] transition-[background-color,border-color,color,transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none motion-reduce:active:scale-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
            className,
          )}
          {...rest}
        >
          {dotElement}
          <Text as="span" size={textPropsSizeMap[size]} weight="medium" className="leading-normal">{displayContent}</Text>
        </div>
      )
    }

    return (
      <div
        ref={ref}
        role={isClickable ? 'button' : 'status'}
        tabIndex={isClickable ? 0 : undefined}
        aria-label={ariaLabel ?? `${color} status`}
        onClick={onClick}
        onKeyDown={
          isClickable && onClick
            ? (e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  onClick(e as unknown as React.MouseEvent<HTMLDivElement>)
                }
              }
            : undefined
        }
        className={cn(
          'inline-flex shrink-0 items-center justify-center rounded-full ring-4',
          dotSizeMap[size],
          colorMap[color],
          isClickable &&
            'cursor-pointer active:scale-[0.96] transition-[transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none motion-reduce:active:scale-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
          className,
        )}
        {...rest}
      />
    )
  },
)

StatusIndicator.displayName = 'StatusIndicator'

export { StatusIndicator }
export type { StatusIndicatorProps, StatusColor }
