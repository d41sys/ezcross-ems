'use client'

import * as React from 'react'
import * as DropdownMenuPrimitive from '@radix-ui/react-dropdown-menu'
import { Check, ChevronRight } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Text } from './text'
import { SlidingHighlight } from './internal/sliding-highlight'
import { useScrollFade } from './internal/use-scroll-fade'
import {
  OVERLAY_PANEL,
  OVERLAY_ANIMATION,
  MENU_ACTIVE,
  MENU_HIGHLIGHT,
  MENU_ITEM,
  MENU_ITEM_DANGER,
  MENU_LABEL,
  MENU_SEPARATOR,
  MENU_SHORTCUT,
  MENU_INDICATOR,
} from './internal/overlay-classes'

const DropdownMenu = DropdownMenuPrimitive.Root
const DropdownMenuTrigger = DropdownMenuPrimitive.Trigger
const DropdownMenuGroup = DropdownMenuPrimitive.Group
const DropdownMenuPortal = DropdownMenuPrimitive.Portal
const DropdownMenuSub = DropdownMenuPrimitive.Sub

const DropdownMenuSubTrigger = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.SubTrigger>,
  React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.SubTrigger> & {
    inset?: boolean
  }
>(({ className, inset, children, ...props }, ref) => (
  <DropdownMenuPrimitive.SubTrigger
    ref={ref}
    className={cn(
      MENU_ITEM,
      inset && 'pl-8',
      className
    )}
    {...props}
  >
    {children}
    <ChevronRight className="ml-auto size-4 text-(--text-muted)" />
  </DropdownMenuPrimitive.SubTrigger>
))
DropdownMenuSubTrigger.displayName = DropdownMenuPrimitive.SubTrigger.displayName

const DropdownMenuSubContent = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.SubContent>,
  React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.SubContent>
>(({ className, sideOffset = 6, alignOffset = -5, children, ...props }, ref) => (
  <DropdownMenuPrimitive.SubContent
    ref={ref}
    sideOffset={sideOffset}
    alignOffset={alignOffset}
    data-slot="dropdown-sub-content"
    className={cn(
      'relative isolate z-50 min-w-[8rem] overflow-hidden p-1 flex flex-col gap-px',
      OVERLAY_PANEL,
      OVERLAY_ANIMATION,
      className
    )}
    {...props}
  >
    <SlidingHighlight active={MENU_ACTIVE} className={MENU_HIGHLIGHT} />
    {children}
  </DropdownMenuPrimitive.SubContent>
))
DropdownMenuSubContent.displayName = DropdownMenuPrimitive.SubContent.displayName

const DropdownMenuContent = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.Content>
>(({ className, sideOffset = 4, children, ...props }, ref) => (
  <DropdownMenuPrimitive.Portal>
    <DropdownMenuPrimitive.Content
      ref={ref}
      sideOffset={sideOffset}
      data-slot="dropdown-content"
      className={cn(
        // At least the trigger's width (8rem floor for icon triggers); grows to fit the longest item.
        'relative isolate z-50 w-max min-w-[max(8rem,var(--radix-dropdown-menu-trigger-width))] max-w-[min(32rem,calc(100vw-2rem))] overflow-hidden p-1 flex flex-col gap-px',
        OVERLAY_PANEL,
        OVERLAY_ANIMATION,
        className
      )}
      {...props}
    >
      <SlidingHighlight active={MENU_ACTIVE} className={MENU_HIGHLIGHT} />
      {children}
    </DropdownMenuPrimitive.Content>
  </DropdownMenuPrimitive.Portal>
))
DropdownMenuContent.displayName = DropdownMenuPrimitive.Content.displayName

/** Long part of a menu: its rows scroll with faded edges while the rest of the menu stays put. */
const DropdownMenuScrollArea = ({ className, children, ...props }: React.HTMLAttributes<HTMLDivElement>) => {
  const { ref, onScroll, className: fade } = useScrollFade<HTMLDivElement>()
  return (
    <div
      ref={ref}
      onScroll={onScroll}
      data-slot="dropdown-scroll-area"
      data-highlight-scope=""
      className={cn('relative isolate min-h-0 overflow-y-auto rounded-[6px]', fade, className)}
      {...props}
    >
      <SlidingHighlight active={MENU_ACTIVE} className={MENU_HIGHLIGHT} />
      <div className="flex flex-col gap-px">{children}</div>
    </div>
  )
}
DropdownMenuScrollArea.displayName = 'DropdownMenuScrollArea'

export interface DropdownMenuItemProps
  extends React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.Item> {
  inset?: boolean
  danger?: boolean
  highlight?: boolean
}

const DropdownMenuItem = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.Item>,
  DropdownMenuItemProps
>(({ className, inset, danger, highlight, ...props }, ref) => (
  <DropdownMenuPrimitive.Item
    ref={ref}
    data-slot="dropdown-item"
    data-variant={danger ? 'danger' : undefined}
    className={cn(
      MENU_ITEM,
      danger && MENU_ITEM_DANGER,
      highlight &&
        'text-(--accent-text) font-medium [&_svg]:text-(--accent-text)',
      inset && 'pl-8',
      className
    )}
    {...props}
  />
))
DropdownMenuItem.displayName = DropdownMenuPrimitive.Item.displayName

const DropdownMenuCheckboxItem = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.CheckboxItem>,
  React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.CheckboxItem>
>(({ className, children, checked, ...props }, ref) => (
  <DropdownMenuPrimitive.CheckboxItem
    ref={ref}
    data-slot="dropdown-checkbox-item"
    className={cn(
      MENU_ITEM,
      'pl-8 pr-2',
      className
    )}
    checked={checked}
    {...props}
  >
    <span className={MENU_INDICATOR}>
      <DropdownMenuPrimitive.ItemIndicator>
        <Check className="size-4" />
      </DropdownMenuPrimitive.ItemIndicator>
    </span>
    {children}
  </DropdownMenuPrimitive.CheckboxItem>
))
DropdownMenuCheckboxItem.displayName = DropdownMenuPrimitive.CheckboxItem.displayName

const DropdownMenuLabel = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.Label>,
  React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.Label> & {
    inset?: boolean
  }
>(({ className, inset, ...props }, ref) => (
  <DropdownMenuPrimitive.Label
    ref={ref}
    data-slot="dropdown-label"
    className={cn(
      MENU_LABEL,
      inset && 'pl-8',
      className
    )}
    {...props}
  />
))
DropdownMenuLabel.displayName = DropdownMenuPrimitive.Label.displayName

const DropdownMenuSeparator = React.forwardRef<
  React.ElementRef<typeof DropdownMenuPrimitive.Separator>,
  React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.Separator>
>(({ className, ...props }, ref) => (
  <DropdownMenuPrimitive.Separator
    ref={ref}
    data-slot="dropdown-separator"
    className={cn(MENU_SEPARATOR, className)}
    {...props}
  />
))
DropdownMenuSeparator.displayName = DropdownMenuPrimitive.Separator.displayName

const DropdownMenuShortcut = ({
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement>) => (
  <Text
    as="span"
    data-slot="menu-shortcut"
    className={cn(MENU_SHORTCUT, className)}
    {...props}
  />
)
DropdownMenuShortcut.displayName = 'DropdownMenuShortcut'

export {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuCheckboxItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuScrollArea,
  DropdownMenuGroup,
  DropdownMenuPortal,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
}
