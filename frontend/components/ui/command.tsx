"use client"

import * as React from "react"
import * as DialogPrimitive from "@radix-ui/react-dialog"
import { type DialogProps } from "@radix-ui/react-dialog"
import { Command as CommandPrimitive } from "cmdk"
import { Search, X } from '@/components/ui/solar-icons'
import { Kbd, KbdGroup } from "./kbd"

import { cn } from "@/lib/utils"
import { Text } from "./text"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { SlidingHighlight } from "./internal/sliding-highlight"

const Command = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive>,
  React.ComponentPropsWithoutRef<typeof CommandPrimitive>
>(({ className, ...props }, ref) => (
  <CommandPrimitive
    ref={ref}
    className={cn(
      "flex h-full w-full flex-col overflow-hidden rounded-md bg-popover text-popover-foreground",
      className
    )}
    {...props}
  />
))
Command.displayName = CommandPrimitive.displayName

export interface CommandDialogProps extends DialogProps {
  showCloseButton?: boolean
}

const CommandDialog = ({ children, showCloseButton = true, ...props }: CommandDialogProps) => {
  return (
    <Dialog {...props}>
      <DialogContent overlayClassName="bg-black/25" showCloseButton={false} className="overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none">
        <DialogTitle className="sr-only">Command palette</DialogTitle>
        <Command className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-(--text-muted) [&_[cmdk-group]:not([hidden])_~[cmdk-group]]:pt-0 [&_[cmdk-group]]:px-2 [&_[cmdk-input-wrapper]]:h-11 [&_[cmdk-input-wrapper]]:pr-11 [&_[cmdk-input-wrapper]_svg]:h-4 [&_[cmdk-input-wrapper]_svg]:w-4 [&_[cmdk-input]]:h-11 [&_[cmdk-item]]:px-2.5 [&_[cmdk-item]]:py-2.5 [&_[cmdk-item]_svg]:h-4 [&_[cmdk-item]_svg]:w-4">
          {children}
        </Command>
        {showCloseButton && (
          <DialogPrimitive.Close
            aria-label="Close"
            className="absolute right-3 top-[22px] -translate-y-1/2 inline-flex size-8 items-center justify-center rounded-full text-(--text-muted) transition-colors hover:bg-(--surface-subtle) hover:text-(--text-default) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50"
          >
            <X className="size-4" aria-hidden="true" />
            <Text as="span" className="sr-only">Close</Text>
          </DialogPrimitive.Close>
        )}
      </DialogContent>
    </Dialog>
  )
}
CommandDialog.displayName = "CommandDialog"

const CommandInput = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive.Input>,
  React.ComponentPropsWithoutRef<typeof CommandPrimitive.Input>
>(({ className, ...props }, ref) => (
  <div className="flex h-11 items-center border-b border-(--border-subtle) px-3" cmdk-input-wrapper="">
    <Search className="mr-2 h-4 w-4 shrink-0 text-(--text-muted) opacity-50" />
    <CommandPrimitive.Input
      ref={ref}
      className={cn(
        "flex h-11 w-full rounded-md bg-transparent py-3 text-sm outline-none placeholder:text-(--text-muted) focus-visible:shadow-none focus-visible:ring-0 disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    />
  </div>
))

CommandInput.displayName = CommandPrimitive.Input.displayName

const CommandList = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof CommandPrimitive.List>
>(({ className, children, ...props }, ref) => (
    <CommandPrimitive.List
      ref={ref}
      className={cn(
        "max-h-[min(22rem,50dvh)] overflow-y-auto overscroll-contain overflow-x-hidden [&_[cmdk-list-sizer]]:relative [&_[cmdk-list-sizer]]:isolate",
        className
      )}
      {...props}
    >
      <SlidingHighlight active="[cmdk-item][data-selected=true]:not([data-disabled=true])" className="rounded-[7px] bg-(--surface-subtle)" />
      {children}
    </CommandPrimitive.List>
))

CommandList.displayName = CommandPrimitive.List.displayName

const CommandEmpty = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive.Empty>,
  React.ComponentPropsWithoutRef<typeof CommandPrimitive.Empty>
>((props, ref) => (
  <CommandPrimitive.Empty
    ref={ref}
    className="py-8 text-center text-sm text-muted-foreground"
    {...props}
  />
))

CommandEmpty.displayName = CommandPrimitive.Empty.displayName

const CommandGroup = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive.Group>,
  React.ComponentPropsWithoutRef<typeof CommandPrimitive.Group>
>(({ className, ...props }, ref) => (
  <CommandPrimitive.Group
    ref={ref}
    className={cn(
      "overflow-hidden p-1 text-foreground [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-(--text-muted)",
      className
    )}
    {...props}
  />
))

CommandGroup.displayName = CommandPrimitive.Group.displayName

const CommandSeparator = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive.Separator>,
  React.ComponentPropsWithoutRef<typeof CommandPrimitive.Separator>
>(({ className, ...props }, ref) => (
  <CommandPrimitive.Separator
    ref={ref}
    // Inset hairline that fades out at both ends, with breathing room above and below.
    className={cn("mx-3 my-1.5 h-px bg-[linear-gradient(to_right,transparent,var(--border-default)_16%,var(--border-default)_84%,transparent)]", className)}
    {...props}
  />
))
CommandSeparator.displayName = CommandPrimitive.Separator.displayName

/** Leading icon slot of a CommandItem (muted, 16px). */
const CommandItemIcon = React.forwardRef<
  HTMLSpanElement,
  React.HTMLAttributes<HTMLSpanElement>
>(({ className, ...props }, ref) => (
  <span
    ref={ref}
    aria-hidden="true"
    className={cn("inline-flex shrink-0 text-(--text-muted) [&>svg]:size-4", className)}
    {...props}
  />
))
CommandItemIcon.displayName = "CommandItemIcon"

/** Trailing secondary text of a CommandItem; hidden below `md` so labels never wrap. */
const CommandItemDescription = React.forwardRef<HTMLElement, React.ComponentPropsWithoutRef<typeof Text>>(
  ({ className, ...props }, ref) => (
    <Text
      ref={ref}
      as="span"
      size="xs"
      tone="muted"
      className={cn("ml-auto hidden shrink-0 truncate md:block", className)}
      {...props}
    />
  )
)
CommandItemDescription.displayName = "CommandItemDescription"

export interface CommandItemProps
  extends React.ComponentPropsWithoutRef<typeof CommandPrimitive.Item> {
  /** Leading icon (e.g. a lucide icon element) rendered in the muted icon slot. */
  icon?: React.ReactNode
  /** Trailing secondary text, right-aligned and hidden on narrow screens. */
  description?: React.ReactNode
}

const CommandItem = React.forwardRef<
  React.ElementRef<typeof CommandPrimitive.Item>,
  CommandItemProps
>(({ className, children, icon, description, ...props }, ref) => {
  const slotted = icon != null || description != null
  return (
    <CommandPrimitive.Item
      ref={ref}
      className={cn(
        "relative flex min-h-9 cursor-default gap-2.5 select-none items-center rounded-[7px] px-2.5 py-2 text-sm outline-none data-[selected=true]:text-(--text-default) data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
        className
      )}
      {...props}
    >
      {slotted ? (
        <>
          {icon != null && <CommandItemIcon>{icon}</CommandItemIcon>}
          <Text as="span" truncate className="min-w-0 flex-1">
            {children}
          </Text>
          {description != null && <CommandItemDescription>{description}</CommandItemDescription>}
        </>
      ) : (
        children
      )}
    </CommandPrimitive.Item>
  )
})

CommandItem.displayName = CommandPrimitive.Item.displayName

const CommandShortcut = ({
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement>) => {
  return (
    <Text
      as="span"
      data-slot="menu-shortcut"
      className={cn(
        "ml-auto text-xs tracking-widest text-muted-foreground",
        className
      )}
      {...props}
    />
  )
}
CommandShortcut.displayName = "CommandShortcut"

const CommandFooter = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, children, ...props }, ref) => {
  return (
    <div
      ref={ref}
      className={cn(
        "flex items-center gap-3 border-t border-(--border-subtle) px-3 py-2 text-xs text-(--text-muted)",
        className
      )}
      aria-hidden="true"
      {...props}
    >
      {children ?? (
        <>
          <div className="flex items-center gap-1.5">
            <KbdGroup>
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd>
            </KbdGroup>
            <Text as="span" size="xs" tone="muted">Navigate</Text>
          </div>
          <div className="flex items-center gap-1.5">
            <Kbd>↵</Kbd>
            <Text as="span" size="xs" tone="muted">Select</Text>
          </div>
          <div className="flex items-center gap-1.5">
            <Kbd>Esc</Kbd>
            <Text as="span" size="xs" tone="muted">Close</Text>
          </div>
        </>
      )}
    </div>
  )
})
CommandFooter.displayName = "CommandFooter"

export {
  Command,
  CommandDialog,
  CommandInput,
  CommandList,
  CommandEmpty,
  CommandGroup,
  CommandItem,
  CommandItemIcon,
  CommandItemDescription,
  CommandShortcut,
  CommandSeparator,
  CommandFooter,
}
