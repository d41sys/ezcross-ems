import type { CSSProperties, ReactNode } from 'react'
import { cn } from '../../lib/utils'

export interface IconTileProps {
  children: ReactNode
  size?: 'sm' | 'md' | 'lg'
  variant?: 'default' | 'subtle' | 'brand'
  className?: string
  style?: CSSProperties
}

const sizeClasses: Record<NonNullable<IconTileProps['size']>, string> = {
  sm: 'size-7 rounded-md [&_svg]:size-3.5',
  md: 'size-8 rounded-md [&_svg]:size-4',
  lg: 'size-10 rounded-md [&_svg]:size-5',
}

const variantClasses: Record<NonNullable<IconTileProps['variant']>, string> = {
  default: 'bg-(--surface-subtle) text-(--text-soft)',
  subtle: 'bg-(--surface-light-gray) text-(--text-muted)',
  brand: 'bg-[color-mix(in_srgb,var(--interactive-primary-bg)_12%,transparent)] text-(--accent-text)',
}

/**
 * Rounded icon container used in metric cards, experiment rows,
 * and quick-action tiles. Pure visual — no text, aria-hidden by default.
 */
export function IconTile({
  children,
  size = 'md',
  variant = 'default',
  className,
  style,
}: IconTileProps) {
  return (
    <span
      className={cn(
        'flex shrink-0 items-center justify-center transition-colors',
        sizeClasses[size],
        variantClasses[variant],
        className,
      )}
      style={style}
      aria-hidden="true"
    >
      {children}
    </span>
  )
}
