'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'

export type LegendShape = 'dot' | 'square' | 'line' | 'dashed'

export interface LegendItem {
  label: React.ReactNode
  color: string
  shape?: LegendShape
  value?: React.ReactNode
}

export interface LegendProps extends React.HTMLAttributes<HTMLDivElement> {
  items: LegendItem[]
  orientation?: 'horizontal' | 'vertical'
  onItemHover?: (index: number | null) => void
}

function resolveColorStyle(color: string, shape: LegendShape): React.CSSProperties {
  const cssColor = color.startsWith('--') ? `var(${color})` : color
  if (shape === 'line') {
    return { backgroundColor: cssColor }
  }
  if (shape === 'dashed') {
    return { borderColor: cssColor }
  }
  return { backgroundColor: cssColor }
}

export const Legend = React.forwardRef<HTMLDivElement, LegendProps>(
  ({ items, orientation = 'horizontal', onItemHover, className, ...props }, ref) => {
    return (
      <div
        ref={ref}
        role="list"
        className={cn(
          'flex',
          orientation === 'horizontal' ? 'flex-wrap items-center gap-x-4 gap-y-2' : 'flex-col gap-2',
          className,
        )}
        onMouseLeave={() => onItemHover?.(null)}
        {...props}
      >
        {items.map((item, index) => {
          const shape: LegendShape = item.shape ?? 'dot'
          const style = resolveColorStyle(item.color, shape)

          return (
            <div
              key={index}
              role="listitem"
              tabIndex={onItemHover ? 0 : undefined}
              onMouseEnter={() => onItemHover?.(index)}
              onFocus={() => onItemHover?.(index)}
              onBlur={() => onItemHover?.(null)}
              className={cn(
                'inline-flex items-center gap-1.5 select-none transition-opacity duration-150',
                onItemHover && 'cursor-pointer hover:opacity-80 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-(--interactive-primary-bg)',
              )}
            >
              {shape === 'dot' && (
                <span
                  className="size-2 shrink-0 rounded-full"
                  style={style}
                  aria-hidden="true"
                />
              )}
              {shape === 'square' && (
                <span
                  className="size-2 shrink-0 rounded-(--radius-xs)"
                  style={style}
                  aria-hidden="true"
                />
              )}
              {shape === 'line' && (
                <span
                  className="h-0.5 w-3.5 shrink-0 rounded-full"
                  style={style}
                  aria-hidden="true"
                />
              )}
              {shape === 'dashed' && (
                <span
                  className="h-0 w-3.5 shrink-0 border-t border-dashed"
                  style={style}
                  aria-hidden="true"
                />
              )}

              <Text variant="eyebrow" size="xs" tone="muted" className="leading-none">
                {item.label}
              </Text>

              {item.value != null && (
                <Text variant="numeric" size="xs" className="ml-0.5 leading-none">
                  {item.value}
                </Text>
              )}
            </div>
          )
        })}
      </div>
    )
  },
)

Legend.displayName = 'Legend'
