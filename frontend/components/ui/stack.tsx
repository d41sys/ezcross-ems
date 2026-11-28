import * as React from 'react'
import { cn } from '@/lib/utils'
import type { AsElement } from './internal/polymorphic'

/**
 * Stack — the single layout primitive.
 *
 * Flex by default (`direction`, `gap`, `align`, `justify`, `wrap`).
 * Passing `columns` switches to CSS grid; responsive columns take
 * `{ base, sm, md, lg }`. Class maps are literal strings so Tailwind v4
 * can see every class at build time.
 */

type StackDirection = 'row' | 'column'
type StackAlign = 'start' | 'center' | 'end' | 'stretch' | 'baseline'
type StackJustify = 'start' | 'center' | 'end' | 'between' | 'around' | 'evenly'
type StackGap = 0 | 0.5 | 1 | 1.5 | 2 | 2.5 | 3 | 4 | 5 | 6 | 8 | 10 | 12 | 16
type StackColumnCount = 1 | 2 | 3 | 4 | 5 | 6 | 12
type StackColumns =
  | StackColumnCount
  | { base?: StackColumnCount; sm?: StackColumnCount; md?: StackColumnCount; lg?: StackColumnCount }

export interface StackProps extends React.HTMLAttributes<HTMLElement> {
  /** Main axis for flex layout. Ignored when `columns` is set. */
  direction?: StackDirection
  /** Cross-axis alignment (`align-items`). */
  align?: StackAlign
  /** Main-axis distribution (`justify-content`). */
  justify?: StackJustify
  /** Gap in Tailwind spacing units. */
  gap?: StackGap
  /** Allow flex items to wrap. */
  wrap?: boolean
  /** Switch to a CSS grid with this many equal columns (or a responsive map). */
  columns?: StackColumns
  /** Rendered element; defaults to `div`. Use semantic tags (`ul`, `section`, `dl`) where they apply. */
  as?: AsElement
}

const directionClasses: Record<StackDirection, string> = {
  row: 'flex-row',
  column: 'flex-col',
}

const alignClasses: Record<StackAlign, string> = {
  start: 'items-start',
  center: 'items-center',
  end: 'items-end',
  stretch: 'items-stretch',
  baseline: 'items-baseline',
}

const justifyClasses: Record<StackJustify, string> = {
  start: 'justify-start',
  center: 'justify-center',
  end: 'justify-end',
  between: 'justify-between',
  around: 'justify-around',
  evenly: 'justify-evenly',
}

const gapClasses: Record<StackGap, string> = {
  0: 'gap-0',
  0.5: 'gap-0.5',
  1: 'gap-1',
  1.5: 'gap-1.5',
  2: 'gap-2',
  2.5: 'gap-2.5',
  3: 'gap-3',
  4: 'gap-4',
  5: 'gap-5',
  6: 'gap-6',
  8: 'gap-8',
  10: 'gap-10',
  12: 'gap-12',
  16: 'gap-16',
}

const columnClasses = {
  base: { 1: 'grid-cols-1', 2: 'grid-cols-2', 3: 'grid-cols-3', 4: 'grid-cols-4', 5: 'grid-cols-5', 6: 'grid-cols-6', 12: 'grid-cols-12' },
  sm: { 1: 'sm:grid-cols-1', 2: 'sm:grid-cols-2', 3: 'sm:grid-cols-3', 4: 'sm:grid-cols-4', 5: 'sm:grid-cols-5', 6: 'sm:grid-cols-6', 12: 'sm:grid-cols-12' },
  md: { 1: 'md:grid-cols-1', 2: 'md:grid-cols-2', 3: 'md:grid-cols-3', 4: 'md:grid-cols-4', 5: 'md:grid-cols-5', 6: 'md:grid-cols-6', 12: 'md:grid-cols-12' },
  lg: { 1: 'lg:grid-cols-1', 2: 'lg:grid-cols-2', 3: 'lg:grid-cols-3', 4: 'lg:grid-cols-4', 5: 'lg:grid-cols-5', 6: 'lg:grid-cols-6', 12: 'lg:grid-cols-12' },
} satisfies Record<'base' | 'sm' | 'md' | 'lg', Record<StackColumnCount, string>>

function gridColumnClasses(columns: StackColumns) {
  if (typeof columns === 'number') return columnClasses.base[columns]
  return cn(
    columns.base && columnClasses.base[columns.base],
    columns.sm && columnClasses.sm[columns.sm],
    columns.md && columnClasses.md[columns.md],
    columns.lg && columnClasses.lg[columns.lg],
  )
}

export const Stack = React.forwardRef<HTMLElement, StackProps>(
  ({ direction = 'column', align, justify, gap, wrap = false, columns, as = 'div', className, ...props }, ref) => {
    // Typed as one tag for JSX: the union of every HTML tag is too large for the checker.
    const Component = as as 'div'
    const isGrid = columns !== undefined
    return (
      <Component
        ref={ref as React.Ref<HTMLDivElement>}
        data-slot="stack"
        className={cn(
          isGrid ? cn('grid', gridColumnClasses(columns)) : cn('flex', directionClasses[direction], wrap && 'flex-wrap'),
          gap !== undefined && gapClasses[gap],
          align && alignClasses[align],
          justify && justifyClasses[justify],
          className,
        )}
        {...props}
      />
    )
  },
)
Stack.displayName = 'Stack'
