'use client'

/**
 * ToggleGroup — canonical segmented control (Radix ToggleGroup).
 *
 * Exact concentric geometry across every segmented toggle in the workbench:
 * - Outer track: `rounded-[9px]`, `1px` hairline border, `p-[2px]` uniform inset, `gap-[2px]` equal inter-item gap.
 * - Inner items, sliding active thumb, and sliding hover highlight: `rounded-[6px]` (`9px - 1px - 2px = 6px`).
 * - `size="sm"` produces a 28px control (`22px` items + `2px` inset + `1px` border on each side) matching `h-7` controls.
 * - `size="md"` produces a 30px control (`24px` items + `2px` inset + `1px` border on each side).
 */

import * as React from 'react'
import * as ToggleGroupPrimitive from '@radix-ui/react-toggle-group'
import { motion, useReducedMotion } from 'framer-motion'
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
export type ToggleGroupProps = RootProps & {
  size?: ToggleGroupSize
  /** Size every option column equally (`grid-flow-col auto-cols-fr`). */
  equalWidth?: boolean
}

const ToggleGroupRoot = React.forwardRef<React.ElementRef<typeof ToggleGroupPrimitive.Root>, ToggleGroupProps>(
  ({ className, size = 'md', equalWidth = false, ...props }, ref) => {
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
          className={cn(
            // One line at every width: options that do not fit slide sideways instead of starting a second row.
            'relative isolate max-w-full flex-nowrap items-center gap-[2px] overflow-x-auto rounded-[9px] border border-(--border-subtle) bg-(--surface-subtle) p-[2px] [scrollbar-width:none]',
            equalWidth ? 'inline-grid auto-cols-fr grid-flow-col' : 'inline-flex',
            className,
          )}
          {...rootProps}
        >
          <SlidingHighlight
            items="[data-slot=toggle-group-item]:not([disabled]):not([data-state=on])"
            className="rounded-[6px] bg-(--surface-hover)"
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
  const reduceMotion = useReducedMotion()
  const isOn = selected.includes(value)

  return (
    <ToggleGroupPrimitive.Item
      ref={ref}
      value={value}
      data-slot="toggle-group-item"
      className={cn(
        'relative inline-flex flex-1 select-none items-center justify-center whitespace-nowrap rounded-[6px] transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
        'disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-3.5 [&_svg]:shrink-0',
        size === 'sm' ? 'h-[22px] px-2.5 text-xs' : 'h-6 px-3 text-xs',
        'text-(--text-muted) hover:text-(--text-default)',
        'data-[state=on]:font-medium data-[state=on]:text-(--text-default)',
        !sliding && 'data-[state=on]:border data-[state=on]:border-(--border-default) data-[state=on]:bg-(--surface-bg) dark:data-[state=on]:bg-(--graphite-700)',
        className,
      )}
      {...props}
    >
      {sliding && isOn && (
        <motion.span
          layoutId={layoutId}
          aria-hidden="true"
          className="absolute inset-0 rounded-[6px] border border-(--border-default) bg-(--surface-bg) dark:bg-(--graphite-700)"
          transition={reduceMotion ? { duration: 0 } : { duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
        />
      )}
      <span className="relative inline-flex items-center justify-center gap-1.5 leading-none">{children}</span>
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
  equalWidth?: boolean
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
