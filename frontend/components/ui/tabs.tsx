'use client'

import * as React from 'react'
import * as TabsPrimitive from '@radix-ui/react-tabs'
import { motion, useReducedMotion } from 'framer-motion'
import type { LucideIcon } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { SlidingHighlight } from './internal/sliding-highlight'

/**
 * Tabs — underline only. Option switches (segmented pills) are ToggleGroup.
 * The 2px indicator slides between triggers (framer-motion `layoutId`), the
 * same motion as the ToggleGroup pill. `orientation="vertical"` turns the list into a
 * side rail: the active row's surface glides between rows and panels enter on the y axis.
 */
type TabsOrientation = 'horizontal' | 'vertical'

const TabsContext = React.createContext<{
  value: string | undefined
  layoutId: string
  direction: 1 | -1
  orientation: TabsOrientation
}>({
  value: undefined,
  layoutId: 'tabs-indicator',
  direction: 1,
  orientation: 'horizontal',
})

const Tabs = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Root>
>(({ value, defaultValue, onValueChange, orientation = 'horizontal', ...props }, ref) => {
  const layoutId = `tabs-indicator-${React.useId()}`
  const [uncontrolled, setUncontrolled] = React.useState(defaultValue)
  const current = value ?? uncontrolled
  const rootRef = React.useRef<HTMLDivElement | null>(null)
  // Panels slide in from the side of the tab that was picked (right of the old tab → from the right).
  const [direction, setDirection] = React.useState<1 | -1>(1)
  const context = React.useMemo(
    () => ({ value: current, layoutId, direction, orientation }),
    [current, layoutId, direction, orientation]
  )

  return (
    <TabsContext.Provider value={context}>
      <TabsPrimitive.Root
        ref={(node) => {
          rootRef.current = node
          if (typeof ref === 'function') ref(node)
          else if (ref) ref.current = node
        }}
        value={current}
        orientation={orientation}
        onValueChange={(next) => {
          const order = Array.from(
            rootRef.current?.querySelectorAll<HTMLElement>('[data-slot=tabs-trigger]') ?? [],
            (el) => el.dataset.value
          )
          const from = order.indexOf(current)
          const to = order.indexOf(next)
          if (from !== -1 && to !== -1 && from !== to) setDirection(to > from ? 1 : -1)
          setUncontrolled(next)
          onValueChange?.(next)
        }}
        {...props}
      />
    </TabsContext.Provider>
  )
})
Tabs.displayName = TabsPrimitive.Root.displayName

const TabsList = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.List>
>(({ className, children, onScroll, ...props }, ref) => {
  const { orientation } = React.useContext(TabsContext)
  const vertical = orientation === 'vertical'
  const listRef = React.useRef<HTMLDivElement | null>(null)
  const [fade, setFade] = React.useState<{ left: boolean; right: boolean }>({ left: false, right: false })

  const updateFade = React.useCallback(() => {
    if (vertical) return
    const el = listRef.current
    if (!el) return
    const left = el.scrollLeft > 4
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 4
    setFade((prev) => (prev.left === left && prev.right === right ? prev : { left, right }))
  }, [vertical])

  React.useEffect(() => {
    if (vertical) return
    const el = listRef.current
    if (!el) return
    updateFade()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(updateFade)
    observer.observe(el)
    return () => observer.disconnect()
  }, [vertical, updateFade])

  return (
    <TabsPrimitive.List
      ref={(node) => {
        listRef.current = node
        if (typeof ref === 'function') ref(node)
        else if (ref) ref.current = node
      }}
      onScroll={(e) => {
        updateFade()
        onScroll?.(e)
      }}
      data-slot="tabs-list"
      data-orientation={orientation}
      className={cn(
        'relative isolate flex h-auto bg-transparent p-0',
        vertical
          ? 'w-full flex-col items-stretch gap-0.5'
          : 'w-full flex-nowrap items-center justify-start gap-1 overflow-x-auto border-b border-(--border-subtle) [scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
        !vertical && fade.left && fade.right && '[mask-image:linear-gradient(to_right,transparent,black_20px,black_calc(100%-20px),transparent)]',
        !vertical && fade.left && !fade.right && '[mask-image:linear-gradient(to_right,transparent,black_20px,black)]',
        !vertical && !fade.left && fade.right && '[mask-image:linear-gradient(to_right,black,black_calc(100%-20px),transparent)]',
        className
      )}
      {...props}
    >
      {/* Hover surface glides between triggers; horizontal tabs keep it clear of the underline. The vertical rail uses the
          translucent Hover Wash, so it shows on white and on a tinted block alike. */}
      <SlidingHighlight
        items="[data-slot=tabs-trigger]:not([disabled])"
        inset={vertical ? undefined : { top: 4, bottom: 6 }}
        className={vertical ? 'rounded-md bg-(--surface-hover)' : 'rounded-xs bg-(--surface-200)'}
      />
      {children}
    </TabsPrimitive.List>
  )
})
TabsList.displayName = TabsPrimitive.List.displayName

interface TabsTriggerProps extends React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger> {
  size?: 'default' | 'sm'
  icon?: LucideIcon
}

const TabsTrigger = React.forwardRef<HTMLButtonElement, TabsTriggerProps>(
  ({ className, size = 'default', icon: Icon, value, children, ...props }, ref) => {
    const tabs = React.useContext(TabsContext)
    const reduceMotion = useReducedMotion()
    const vertical = tabs.orientation === 'vertical'
    return (
      <TabsPrimitive.Trigger
        ref={ref}
        value={value}
        data-slot="tabs-trigger"
        data-value={value}
        className={cn(
          'group/tab relative isolate inline-flex items-center gap-1.5 whitespace-nowrap font-medium text-(--text-muted) transition-colors duration-150 hover:text-(--text-default) data-[state=active]:text-(--text-default)',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0',
          vertical
            ? cn(
                'w-full justify-start rounded-md text-left data-[state=active]:font-semibold data-[state=active]:text-(--accent-text)',
                size === 'sm' ? 'px-2.5 py-1.5 text-xs' : 'px-3 py-2 text-sm'
              )
            : cn('-mb-px shrink-0 justify-center', size === 'sm' ? 'px-2.5 pb-2.5 pt-2 text-xs' : 'px-3 pb-3 pt-2.5 text-sm'),
          className
        )}
        {...props}
      >
        {Icon ? <Icon aria-hidden="true" /> : null}
        {children}
        {tabs.value === value && (
          <motion.span
            layoutId={tabs.layoutId}
            aria-hidden="true"
            className={
              vertical
                ? // Vertical rail: the active surface itself glides between rows, in the Selected Wash (DESIGN.md: rows).
                  'pointer-events-none absolute inset-0 -z-10 rounded-md border border-(--interactive-selected-border) bg-(--interactive-selected-bg)'
                : 'pointer-events-none absolute inset-x-2.5 bottom-0 h-0.5 rounded-full bg-(--interactive-primary-bg)'
            }
            transition={reduceMotion ? { duration: 0 } : { duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
          />
        )}
      </TabsPrimitive.Trigger>
    )
  }
)
TabsTrigger.displayName = TabsPrimitive.Trigger.displayName

const TabsContent = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Content>
>(({ className, children, ...props }, ref) => {
  const { direction, orientation } = React.useContext(TabsContext)
  const axis = orientation === 'vertical' ? 'y' : 'x'
  const reduceMotion = useReducedMotion()
  return (
    // asChild: the animated element IS the panel, so callers' layout classes (grid, space-y) still
    // apply to their children. Radix mounts the active panel fresh, so the enter plays on every switch.
    <TabsPrimitive.Content ref={ref} asChild {...props}>
      <motion.div
        data-slot="tabs-content"
        initial={reduceMotion ? false : { opacity: 0, [axis]: direction * 4 }}
        animate={{ opacity: 1, [axis]: 0 }}
        transition={{ duration: 0.16, ease: [0.2, 0, 0, 1] }}
        className={cn(
          'mt-3 will-change-[opacity,transform] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
          className
        )}
      >
        {children}
      </motion.div>
    </TabsPrimitive.Content>
  )
})
TabsContent.displayName = TabsPrimitive.Content.displayName

export { Tabs, TabsList, TabsTrigger, TabsContent }
