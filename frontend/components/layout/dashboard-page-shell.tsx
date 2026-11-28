import type { ComponentPropsWithoutRef, ReactNode } from 'react'

import { cn } from '@/lib/utils'
import { Text } from '@/components/ui'

type DashboardPageShellProps = ComponentPropsWithoutRef<'div'> & {
  header?: ReactNode
  fullHeight?: boolean
  spacing?: 'compact' | 'default' | 'spacious'
  maxWidth?: 'none' | 'xl' | '2xl' | '4xl' | '6xl' | '7xl'
}

const spacingClasses = {
  compact: {
    wrapper: 'm-3 mb-3',
    inner: 'px-4 pb-6 pt-4 sm:px-6 lg:px-5',
    gap: 'gap-4',
  },
  default: {
    wrapper: 'm-3 mb-3',
    inner: 'px-4 pb-10 pt-6 sm:px-6 lg:px-5',
    gap: 'gap-6',
  },
  spacious: {
    wrapper: 'm-4 mb-4',
    inner: 'px-6 pb-12 pt-8 sm:px-8 lg:px-8',
    gap: 'gap-8',
  },
}

const maxWidthClasses = {
  none: '',
  xl: 'max-w-screen-xl mx-auto',
  '2xl': 'max-w-screen-2xl mx-auto',
  '4xl': 'max-w-[96rem] mx-auto',
  '6xl': 'max-w-[120rem] mx-auto',
  '7xl': 'max-w-[160rem] mx-auto',
}

export function DashboardPageShell({
  children,
  className,
  header,
  fullHeight = false,
  spacing = 'default',
  maxWidth = 'none',
  ...rest
}: DashboardPageShellProps) {
  const spacingConfig = spacingClasses[spacing]

  return (
    <div
      data-testid="dashboard-page-shell"
      {...rest}
      className={cn(
        spacingConfig.wrapper,
        maxWidthClasses[maxWidth],
        fullHeight ? 'h-svh overflow-y-auto' : '',
        className,
      )}
    >
      <div
        className={cn(
          'flex min-h-0 flex-col',
          spacingConfig.inner,
          spacingConfig.gap,
        )}
      >
        {header}
        {children}
      </div>
    </div>
  )
}

export interface PageSectionProps {
  children: ReactNode
  className?: string
  width?: 'default' | 'wide' | 'full'
  spacing?: 'compact' | 'default' | 'spacious'
  background?: 'none' | 'subtle' | 'card'
  title?: string
  description?: string
}

const sectionWidthClasses: Record<NonNullable<PageSectionProps['width']>, string> = {
  default: 'mx-auto w-full max-w-5xl',
  wide: 'mx-auto w-full max-w-7xl',
  full: 'w-full',
}

const sectionSpacingClasses = {
  compact: 'px-4 py-4 sm:px-6 lg:px-6',
  default: 'px-4 py-8 sm:px-6 lg:px-8',
  spacious: 'px-6 py-12 sm:px-8 lg:px-10',
}

const sectionBackgroundClasses = {
  none: '',
  subtle: 'bg-(--surface-subtle)',
  card: 'bg-(--surface-default) rounded-(--radius-lg) border border-(--border-subtle)',
}

export function PageSection({
  children,
  className,
  width = 'default',
  spacing = 'default',
  background = 'none',
  title,
  description,
}: PageSectionProps) {
  return (
    <section
      className={cn(
        sectionWidthClasses[width],
        sectionSpacingClasses[spacing],
        sectionBackgroundClasses[background],
        className,
      )}
    >
      {(title || description) && (
        <div className="mb-6">
          {title && (
            <Text as="h2" variant="heading" className="text-xl font-semibold text-(--text-default)">
              {title}
            </Text>
          )}
          {description && (
            <Text size="sm" tone="soft" className="mt-1">
              {description}
            </Text>
          )}
        </div>
      )}
      {children}
    </section>
  )
}
