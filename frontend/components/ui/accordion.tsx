'use client'

import * as React from 'react'
import * as AccordionPrimitive from '@radix-ui/react-accordion'
import { ChevronDownIcon } from './workbench-icons'
import { cn } from '@/lib/utils'

export type AccordionVariant = 'bordered' | 'separated' | 'plain'

export interface AccordionItemData {
  value?: string
  title: React.ReactNode
  content: React.ReactNode
  disabled?: boolean
}

type AccordionContextValue = {
  variant: AccordionVariant
}

const AccordionContext = React.createContext<AccordionContextValue>({
  variant: 'bordered',
})

type AccordionRootProps =
  | (Omit<AccordionPrimitive.AccordionSingleProps, 'type'> & { type?: 'single' })
  | AccordionPrimitive.AccordionMultipleProps

export type AccordionProps = AccordionRootProps & {
  variant?: AccordionVariant
  /** Data shorthand: renders one item per entry instead of `children`. */
  items?: AccordionItemData[]
}

const ROOT_VARIANT: Record<AccordionVariant, string> = {
  bordered: 'rounded-lg border border-(--border-subtle) bg-(--surface-bg) overflow-hidden',
  separated: 'flex flex-col gap-2 bg-transparent',
  plain: 'border-0 rounded-none bg-transparent',
}

/** Radix accordion (single + collapsible by default) with three frames: bordered, separated, plain. */
export const Accordion = React.forwardRef<HTMLDivElement, AccordionProps>(
  ({ variant = 'bordered', items, className, children, ...props }, ref) => {
    const content = items
      ? items.map((item, index) => {
          const value = item.value ?? `item-${index}`
          return (
            <AccordionItem key={value} value={value} disabled={item.disabled}>
              <AccordionTrigger>{item.title}</AccordionTrigger>
              <AccordionContent>{item.content}</AccordionContent>
            </AccordionItem>
          )
        })
      : children
    const rootClassName = cn('w-full', ROOT_VARIANT[variant], className)

    return (
      <AccordionContext.Provider value={{ variant }}>
        {props.type === 'multiple' ? (
          <AccordionPrimitive.Root ref={ref} className={rootClassName} {...props}>
            {content}
          </AccordionPrimitive.Root>
        ) : (
          <AccordionPrimitive.Root ref={ref} collapsible className={rootClassName} {...props} type="single">
            {content}
          </AccordionPrimitive.Root>
        )}
      </AccordionContext.Provider>
    )
  },
)
Accordion.displayName = 'Accordion'

export const AccordionItem = React.forwardRef<
  React.ElementRef<typeof AccordionPrimitive.Item>,
  React.ComponentPropsWithoutRef<typeof AccordionPrimitive.Item>
>(({ className, ...props }, ref) => {
  const { variant } = React.useContext(AccordionContext)

  return (
    <AccordionPrimitive.Item
      ref={ref}
      data-slot="accordion-item"
      className={cn(
        variant === 'bordered' && 'border-b border-(--border-subtle) last:border-b-0',
        variant === 'separated' && 'rounded-lg border border-(--border-subtle) bg-(--surface-bg)',
        variant === 'plain' && 'border-0',
        className,
      )}
      {...props}
    />
  )
})
AccordionItem.displayName = 'AccordionItem'

export interface AccordionTriggerProps
  extends React.ComponentPropsWithoutRef<typeof AccordionPrimitive.Trigger> {
  /** Optional trailing action rendered beside the trigger button inside the header (never nested inside `<button>`). */
  action?: React.ReactNode
}

export const AccordionTrigger = React.forwardRef<
  React.ElementRef<typeof AccordionPrimitive.Trigger>,
  AccordionTriggerProps
>(({ className, children, action, ...props }, ref) => {
  const { variant } = React.useContext(AccordionContext)

  return (
    <AccordionPrimitive.Header
      className={cn(
        'flex min-w-0 items-center transition-colors duration-150',
        variant === 'separated' && 'hover:bg-(--surface-subtle)/60 has-[[data-state=open]]:bg-(--surface-subtle)/60',
      )}
    >
      <AccordionPrimitive.Trigger
        ref={ref}
        data-slot="accordion-trigger"
        className={cn(
          'flex min-w-0 flex-1 items-center justify-between py-4 text-left text-sm font-medium transition-colors hover:text-(--text-default)',
          'focus:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-(--focus-ring) focus-visible:ring-offset-0',
          variant !== 'plain' ? 'px-4' : 'px-0',
          '[&[data-state=open]>svg]:rotate-180 [&[data-state=open]>svg]:text-(--accent-text)',
          className,
        )}
        {...props}
      >
        {children}
        <ChevronDownIcon className="size-3.5 shrink-0 text-(--text-muted) transition-transform duration-150 ease-[cubic-bezier(0.16,1,0.3,1)]" aria-hidden="true" />
      </AccordionPrimitive.Trigger>
      {action ? <div className="flex shrink-0 items-center pr-2">{action}</div> : null}
    </AccordionPrimitive.Header>
  )
})
AccordionTrigger.displayName = AccordionPrimitive.Trigger.displayName

export const AccordionContent = React.forwardRef<
  React.ElementRef<typeof AccordionPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof AccordionPrimitive.Content>
>(({ className, children, ...props }, ref) => {
  const { variant } = React.useContext(AccordionContext)

  return (
    <AccordionPrimitive.Content
      ref={ref}
      data-slot="accordion-content"
      className="overflow-hidden text-sm data-[state=closed]:animate-accordion-up data-[state=open]:animate-accordion-down"
      {...props}
    >
      <div
        className={cn(
          'pb-4 pt-0 text-(--text-muted)',
          variant !== 'plain' ? 'px-4' : 'px-0',
          className,
        )}
      >
        {children}
      </div>
    </AccordionPrimitive.Content>
  )
})
AccordionContent.displayName = AccordionPrimitive.Content.displayName
