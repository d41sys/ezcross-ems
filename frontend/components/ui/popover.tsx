'use client'

import * as React from 'react'
import * as PopoverPrimitive from '@radix-ui/react-popover'

import { cn } from '@/lib/utils'
import { OVERLAY_PANEL, OVERLAY_ANIMATION } from './internal/overlay-classes'

const Popover = PopoverPrimitive.Root

const PopoverTrigger = PopoverPrimitive.Trigger

const PopoverAnchor = PopoverPrimitive.Anchor

/** True inside PopoverContent: pickers render their panel inline instead of nesting a second popover. */
const PopoverContentContext = React.createContext(false)

const PopoverContent = React.forwardRef<
  React.ElementRef<typeof PopoverPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof PopoverPrimitive.Content>
>(({ className, align = 'center', sideOffset = 4, ...props }, ref) => (
  <PopoverPrimitive.Portal>
    <PopoverPrimitive.Content
      ref={ref}
      align={align}
      sideOffset={sideOffset}
      data-slot="popover-content"
      className={cn(
        'z-50 w-72 p-4',
        OVERLAY_PANEL,
        OVERLAY_ANIMATION,
        'origin-[--radix-popover-content-transform-origin]',
        className
      )}
      {...props}
    >
      <PopoverContentContext.Provider value={true}>{props.children}</PopoverContentContext.Provider>
    </PopoverPrimitive.Content>
  </PopoverPrimitive.Portal>
))
PopoverContent.displayName = PopoverPrimitive.Content.displayName

export { Popover, PopoverTrigger, PopoverContent, PopoverAnchor, PopoverContentContext }
