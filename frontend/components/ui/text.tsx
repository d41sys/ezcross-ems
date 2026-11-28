import * as React from 'react'
import { cn } from '@/lib/utils'
import type { AsElement } from './internal/polymorphic'

export type TextVariant =
  | 'display'
  | 'title'
  | 'heading'
  | 'subheading'
  | 'body'
  | 'small'
  | 'caption'
  | 'eyebrow'
  | 'numeric'
  | 'code'
  /** No typography of its own: inherits size, colour and leading from the parent (text inside a Button, Card title, menu row). */
  | 'inherit'

export type TextTone =
  | 'default'
  | 'soft'
  | 'muted'
  | 'brand'
  | 'success'
  | 'warning'
  | 'danger'

export type TextSize = '2xs' | 'xs' | 'sm' | 'base' | 'lg' | 'xl' | '2xl' | '3xl' | '4xl'

export interface TextProps extends React.HTMLAttributes<HTMLElement> {
  /** Typographic role: sets size, weight and default tag. */
  variant?: TextVariant
  as?: AsElement
  /** Colour, independent of the role. */
  tone?: TextTone
  weight?: 'normal' | 'medium' | 'semibold' | 'bold'
  align?: 'left' | 'center' | 'right'
  truncate?: boolean
  mono?: boolean
  /** Size override on top of the variant. */
  size?: TextSize
  leading?: 'none' | 'tight' | 'snug' | 'normal' | 'relaxed'
}

const variantClasses: Record<TextVariant, string> = {
  display: 'text-3xl font-bold tracking-tight text-(--text-default)',
  title: 'text-2xl font-semibold tracking-tight text-(--text-default)',
  heading: 'text-xl font-semibold tracking-tight text-(--text-default)',
  subheading: 'text-lg font-medium text-(--text-default)',
  body: 'text-sm text-(--text-default) leading-relaxed',
  small: 'text-xs text-(--text-soft)',
  caption: 'text-xs text-(--text-muted)',
  eyebrow: 'text-eyebrow text-(--text-muted)',
  numeric: 'text-numeric tabular-nums',
  code: 'font-mono text-xs bg-(--surface-subtle) px-1.5 py-0.5 rounded text-(--text-default)',
  inherit: '',
}

const toneClasses: Record<TextTone, string> = {
  default: 'text-(--text-default)',
  soft: 'text-(--text-soft)',
  muted: 'text-(--text-muted)',
  brand: 'text-(--accent-text)',
  success: 'text-(--success-foreground)',
  warning: 'text-(--warning-foreground)',
  danger: 'text-(--danger-foreground)',
}

const defaultTags: Record<TextVariant, AsElement> = {
  display: 'h1',
  title: 'h2',
  heading: 'h3',
  subheading: 'h4',
  body: 'p',
  small: 'span',
  caption: 'span',
  eyebrow: 'span',
  numeric: 'span',
  code: 'code',
  inherit: 'span',
}

const weightClasses = {
  normal: 'font-normal',
  medium: 'font-medium',
  semibold: 'font-semibold',
  bold: 'font-bold',
}

const sizeClasses: Record<TextSize, string> = {
  '2xs': 'text-2xs',
  xs: 'text-xs',
  sm: 'text-sm',
  base: 'text-base',
  lg: 'text-lg',
  xl: 'text-xl',
  '2xl': 'text-2xl',
  '3xl': 'text-3xl',
  '4xl': 'text-4xl',
}

const leadingClasses: Record<NonNullable<TextProps['leading']>, string> = {
  none: 'leading-none',
  tight: 'leading-tight',
  snug: 'leading-snug',
  normal: 'leading-normal',
  relaxed: 'leading-relaxed',
}

export const Text = React.forwardRef<HTMLElement, TextProps>(
  (
    {
      variant: variantProp,
      as,
      tone,
      weight,
      align,
      truncate,
      mono,
      size,
      leading,
      className,
      children,
      ...props
    },
    ref,
  ) => {
    // An explicit `as` without a variant is a plain element in the DS grammar: it inherits its
    // typography (like the raw tag it replaces) and only applies the props given.
    const variant: TextVariant = variantProp ?? (as ? 'inherit' : 'body')
    // Typed as one tag for JSX: the union of every HTML tag is too large for the checker.
    const Component = (as ?? defaultTags[variant]) as 'p'

    return (
      <Component
        ref={ref as React.Ref<HTMLParagraphElement>}
        data-slot="text"
        className={cn(
          variantClasses[variant],
          tone && toneClasses[tone],
          size && sizeClasses[size],
          weight && weightClasses[weight],
          align === 'center' && 'text-center',
          align === 'right' && 'text-right',
          truncate && 'truncate',
          mono && 'text-numeric',
          leading && leadingClasses[leading],
          className,
        )}
        {...props}
      >
        {children}
      </Component>
    )
  },
)
Text.displayName = 'Text'
