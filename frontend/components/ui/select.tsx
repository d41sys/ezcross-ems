'use client'

import * as React from 'react'
import * as SelectPrimitive from '@radix-ui/react-select'
import { ChevronDown, ChevronUp } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { useFieldControl } from './input'
import { SlidingHighlight } from './internal/sliding-highlight'
import {
  OVERLAY_PANEL,
  OVERLAY_ANIMATION,
  MENU_LIST,
  MENU_ACTIVE,
  MENU_HIGHLIGHT,
  MENU_ITEM,
  MENU_LABEL,
  MENU_SEPARATOR,
} from './internal/overlay-classes'

const Select = SelectPrimitive.Root
const SelectGroup = SelectPrimitive.Group
const SelectValue = SelectPrimitive.Value

const SelectTrigger = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.Trigger>
>(({ className, children, id, ...props }, ref) => {
  const { id: controlId } = useFieldControl(id)
  return (
    <SelectPrimitive.Trigger
      ref={ref}
      id={controlId}
      data-slot="select-trigger"
      className={cn(
        'group flex h-7 w-full min-w-0 items-center justify-between gap-2 rounded-md border border-(--border-default) bg-(--surface-bg) px-2.5 text-sm text-(--text-default) placeholder:text-(--text-muted) transition-[border-color,box-shadow]',
        'focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20',
        'disabled:cursor-not-allowed disabled:opacity-50',
        'data-[state=open]:border-ring',
        '[&>span]:min-w-0 [&>span]:truncate',
        className
      )}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon asChild>
        <ChevronDown
          size={16}
          className="shrink-0 text-(--text-muted) transition-transform duration-150 group-data-[state=open]:rotate-180"
        />
      </SelectPrimitive.Icon>
    </SelectPrimitive.Trigger>
  )
})
SelectTrigger.displayName = SelectPrimitive.Trigger.displayName

const SelectScrollUpButton = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.ScrollUpButton>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.ScrollUpButton>
>(({ className, ...props }, ref) => (
  <SelectPrimitive.ScrollUpButton
    ref={ref}
    className={cn('flex cursor-default items-center justify-center py-1 text-(--text-muted)', className)}
    {...props}
  >
    <ChevronUp size={14} />
  </SelectPrimitive.ScrollUpButton>
))
SelectScrollUpButton.displayName = SelectPrimitive.ScrollUpButton.displayName

const SelectScrollDownButton = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.ScrollDownButton>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.ScrollDownButton>
>(({ className, ...props }, ref) => (
  <SelectPrimitive.ScrollDownButton
    ref={ref}
    className={cn('flex cursor-default items-center justify-center py-1 text-(--text-muted)', className)}
    {...props}
  >
    <ChevronDown size={14} />
  </SelectPrimitive.ScrollDownButton>
))
SelectScrollDownButton.displayName = SelectPrimitive.ScrollDownButton.displayName

const SelectContent = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.Content>
>(({ className, children, position = 'popper', ...props }, ref) => (
  <SelectPrimitive.Portal>
    <SelectPrimitive.Content
      ref={ref}
      data-slot="select-content"
      position={position}
      className={cn(
        // At least the trigger's width; grows to fit the longest option instead of wrapping it.
        'relative z-50 max-h-96 w-max min-w-(--radix-select-trigger-width) max-w-[min(32rem,calc(100vw-2rem))] overflow-hidden',
        OVERLAY_PANEL,
        OVERLAY_ANIMATION,
        position === 'popper' && [
          'data-[side=bottom]:translate-y-1 data-[side=top]:-translate-y-1',
          'data-[side=left]:-translate-x-1 data-[side=right]:translate-x-1',
        ],
        className
      )}
      {...props}
    >
      <SelectScrollUpButton />
      <SelectPrimitive.Viewport
        className={cn(
          MENU_LIST,
          "isolate",
          position === 'popper' && 'h-[var(--radix-select-trigger-height)] w-full'
        )}
      >
        <SlidingHighlight active={MENU_ACTIVE} className={MENU_HIGHLIGHT} />
        {children}
      </SelectPrimitive.Viewport>
      <SelectScrollDownButton />
    </SelectPrimitive.Content>
  </SelectPrimitive.Portal>
))
SelectContent.displayName = SelectPrimitive.Content.displayName

const SelectLabel = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.Label>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.Label>
>(({ className, ...props }, ref) => (
  <SelectPrimitive.Label
    ref={ref}
    data-slot="select-label"
    className={cn(MENU_LABEL, className)}
    {...props}
  />
))
SelectLabel.displayName = SelectPrimitive.Label.displayName

const SelectItem = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.Item>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.Item>
>(({ className, children, ...props }, ref) => (
  <SelectPrimitive.Item
    ref={ref}
    data-slot="select-item"
    className={cn(
      MENU_ITEM,
      'w-full justify-between data-[state=checked]:font-medium',
      className
    )}
    {...props}
  >
    <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
    {/* Selected mark: a brand dot (a tick reads as a checkbox). */}
    <SelectPrimitive.ItemIndicator className="flex size-4 shrink-0 items-center justify-center">
      <span aria-hidden="true" className="size-1.5 rounded-full bg-(--accent-text)" />
    </SelectPrimitive.ItemIndicator>
  </SelectPrimitive.Item>
))
SelectItem.displayName = SelectPrimitive.Item.displayName

const SelectSeparator = React.forwardRef<
  React.ElementRef<typeof SelectPrimitive.Separator>,
  React.ComponentPropsWithoutRef<typeof SelectPrimitive.Separator>
>(({ className, ...props }, ref) => (
  <SelectPrimitive.Separator
    ref={ref}
    data-slot="select-separator"
    className={cn(MENU_SEPARATOR, className)}
    {...props}
  />
))
SelectSeparator.displayName = SelectPrimitive.Separator.displayName

export {
  Select,
  SelectGroup,
  SelectValue,
  SelectTrigger,
  SelectContent,
  SelectLabel,
  SelectItem,
  SelectSeparator,
  SelectScrollUpButton,
  SelectScrollDownButton,
}
