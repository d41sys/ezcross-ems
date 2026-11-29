'use client'

/**
 * ToggleGroup — segmented control (Radix ToggleGroup).
 *
 * Track: halfway between `--surface-100` and `--surface-200` (graphite-850 in dark) with `p-1` inset, no border.
 * Selected item is a flat `bg-(--surface-bg)` pill (no shadow); a
 * framer-motion `layoutId` indicator slides between items in single mode, and a shared
 * hover surface glides between items (same motion as Tabs).
 */

import * as React from 'react'
import * as ToggleGroupPrimitive from '@radix-ui/react-toggle-group'
import { motion } from 'framer-motion'
import { cn } from '@/lib/utils'
import { SlidingHighlight } from './internal/sliding-highlight'

type ToggleGroupSize = 'sm' | 'md'

interface ToggleGroupContextValue {
  size: ToggleGroupSize
  layoutId: string
  selected: readonly string[]
  sliding: boolean
}

const ToggleGroupContext = React.createContext<ToggleGroupContextValue>({
  size: 'md',
  layoutId: 'toggle-group-indicator',
  selected: [],
  sliding: false,
})

type RootProps = React.ComponentPropsWithoutRef<typeof ToggleGroupPrimitive.Root>
export type ToggleGroupProps = RootProps & { size?: ToggleGroupSize }

const ToggleGroupRoot = React.forwardRef<React.ElementRef<typeof ToggleGroupPrimitive.Root>, ToggleGroupProps>(
  ({ className, size = 'md', ...props }, ref) => {
    const layoutId = `toggle-indicator-${React.useId()}`
    const rawValue = props.value ?? props.defaultValue
    const [uncontrolled, setUncontrolled] = React.useState<string | string[] | undefined>(rawValue)
    const current = props.value ?? uncontrolled
    const selected = Array.isArray(current) ? current : current ? [current] : []
    const sliding = props.type === 'single'

    const context = React.useMemo(
      () => ({ size, layoutId, selected, sliding }),
      // selected is derived from current; join keeps memo stable across equal arrays
      // eslint-disable-next-line react-hooks/exhaustive-deps
      [size, layoutId, selected.join('\u0000'), sliding],
    )

    // Radix is always driven controlled so the "never deselect" rule holds in
    // uncontrolled usage too (defaultValue only seeds local state).
    const rootProps =
      props.type === 'multiple'
        ? {
            ...props,
            defaultValue: undefined,
            value: selected as string[],
            onValueChange: (next: string[]) => {
              setUncontrolled(next)
              props.onValueChange?.(next)
            },
          }
        : {
            ...props,
            defaultValue: undefined,
            value: selected[0] ?? '',
            onValueChange: (next: string) => {
              // Segmented controls never deselect: ignore Radix's empty value.
              if (!next) return
              setUncontrolled(next)
              props.onValueChange?.(next)
            },
          }

    return (
      <ToggleGroupContext.Provider value={context}>
        <ToggleGroupPrimitive.Root
          ref={ref}
          data-slot="toggle-group"
          data-size={size}
          // Both sizes: 2px inset round 24px items, so the control is 28px like the buttons and fields beside it.
          className={cn('relative isolate inline-flex items-center gap-1 rounded-lg bg-[color-mix(in_oklab,var(--surface-100),var(--surface-200))] dark:bg-(--graphite-850) p-0.5', className)}
          {...rootProps}
        >
          <SlidingHighlight
            items="[data-slot=toggle-group-item]:not([disabled]):not([data-state=on])"
            className="rounded-md bg-(--surface-bg)/55 dark:bg-(--graphite-750)"
          />
          {props.children}
        </ToggleGroupPrimitive.Root>
      </ToggleGroupContext.Provider>
    )
  },
)
ToggleGroupRoot.displayName = 'ToggleGroup'

const ToggleGroupItem = React.forwardRef<
  React.ElementRef<typeof ToggleGroupPrimitive.Item>,
  React.ComponentPropsWithoutRef<typeof ToggleGroupPrimitive.Item>
>(({ className, children, value, ...props }, ref) => {
  const { size, layoutId, selected, sliding } = React.useContext(ToggleGroupContext)
  const isOn = selected.includes(value)

  return (
    <ToggleGroupPrimitive.Item
      ref={ref}
      value={value}
      data-slot="toggle-group-item"
      className={cn(
        'relative inline-flex flex-1 select-none items-center justify-center whitespace-nowrap rounded-md transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
        'disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0',
        size === 'sm' ? 'min-h-6 px-2.5 text-xs' : 'min-h-6 px-3 text-sm',
        'text-(--text-muted) hover:text-(--text-default)',
        'data-[state=on]:font-medium data-[state=on]:text-(--text-default)',
        !sliding && 'data-[state=on]:bg-(--surface-bg) dark:data-[state=on]:bg-(--graphite-700)',
        className,
      )}
      {...props}
    >
      {sliding && isOn && (
        <motion.span
          layoutId={layoutId}
          aria-hidden="true"
          className="absolute inset-0 rounded-md bg-(--surface-bg) dark:bg-(--graphite-700)"
          transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
        />
      )}
      <span className="relative inline-flex items-center gap-1.5">{children}</span>
    </ToggleGroupPrimitive.Item>
  )
})
ToggleGroupItem.displayName = 'ToggleGroupItem'

export interface ToggleGroupOption<T extends string> {
  value: T
  label: string
  icon?: React.ReactNode
}

/** Options form: a single-select segmented control built from data instead of children. */
export interface ToggleGroupOptionsProps<T extends string> {
  value: T
  onChange(value: T): void
  options: ToggleGroupOption<T>[]
  size?: ToggleGroupSize
  className?: string
  disabled?: boolean
  'aria-label'?: string
}

type ToggleGroupComponent = {
  <T extends string>(props: ToggleGroupOptionsProps<T> & React.RefAttributes<HTMLDivElement>): React.ReactElement
  (props: ToggleGroupProps & React.RefAttributes<HTMLDivElement>): React.ReactElement
  displayName?: string
}

const ToggleGroup = React.forwardRef<HTMLDivElement, ToggleGroupProps | ToggleGroupOptionsProps<string>>((props, ref) => {
  if ('options' in props && props.options) {
    const { options, onChange, value, ...rest } = props
    return (
      <ToggleGroupRoot ref={ref} type="single" value={value} onValueChange={(next: string) => onChange(next)} {...rest}>
        {options.map((option) => (
          <ToggleGroupItem key={option.value} value={option.value} aria-label={option.label}>
            {option.icon}
            {option.label}
          </ToggleGroupItem>
        ))}
      </ToggleGroupRoot>
    )
  }
  return <ToggleGroupRoot ref={ref} {...(props as ToggleGroupProps)} />
}) as ToggleGroupComponent
ToggleGroup.displayName = 'ToggleGroup'

export { ToggleGroup, ToggleGroupItem }
