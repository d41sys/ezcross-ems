'use client'

import * as React from 'react'
import * as RadioGroupPrimitive from '@radix-ui/react-radio-group'

import { cn } from '@/lib/utils'

type RadioVariant = 'solid' | 'outline'

const RadioGroupContext = React.createContext<{ variant: RadioVariant }>({
  variant: 'solid',
})

export interface RadioGroupProps
  extends React.ComponentPropsWithoutRef<typeof RadioGroupPrimitive.Root> {
  variant?: RadioVariant
}

const RadioGroup = React.forwardRef<
  React.ElementRef<typeof RadioGroupPrimitive.Root>,
  RadioGroupProps
>(({ className, variant = 'solid', ...props }, ref) => {
  return (
    <RadioGroupContext.Provider value={{ variant }}>
      <RadioGroupPrimitive.Root
        ref={ref}
        data-slot="radio-group"
        className={cn('grid gap-2.5', className)}
        {...props}
      />
    </RadioGroupContext.Provider>
  )
})
RadioGroup.displayName = RadioGroupPrimitive.Root.displayName

export interface RadioGroupItemProps
  extends React.ComponentPropsWithoutRef<typeof RadioGroupPrimitive.Item> {
  variant?: RadioVariant
}

const RadioGroupItem = React.forwardRef<
  React.ElementRef<typeof RadioGroupPrimitive.Item>,
  RadioGroupItemProps
>(({ className, variant: itemVariant, ...props }, ref) => {
  const context = React.useContext(RadioGroupContext)
  const variant = itemVariant ?? context.variant

  return (
    <RadioGroupPrimitive.Item
      ref={ref}
      data-slot="radio-group-item"
      data-variant={variant}
      className={cn(
        'aspect-square size-4 shrink-0 rounded-full border transition-[background-color,border-color,color,transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none motion-reduce:active:scale-100 active:scale-[0.96]',
        'focus:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        'disabled:cursor-not-allowed disabled:opacity-50 disabled:pointer-events-none',
        // Unchecked state
        'border-(--border-default) bg-(--surface-bg)',
        // Solid variant
        variant === 'solid' && [
          'data-[state=checked]:border-(--interactive-primary-bg)',
          'data-[state=checked]:bg-(--interactive-primary-bg)',
          'data-[state=checked]:text-white',
        ],
        // Outline variant
        variant === 'outline' && [
          'data-[state=checked]:border-(--interactive-primary-bg)',
          'data-[state=checked]:bg-(--surface-bg)',
          'data-[state=checked]:text-(--interactive-primary-bg)',
        ],
        className
      )}
      {...props}
    >
      <RadioGroupPrimitive.Indicator className="flex items-center justify-center animate-in zoom-in-75 duration-100">
        {variant === 'solid' ? (
          <span aria-hidden="true" className="size-1 rounded-full bg-white" />
        ) : (
          <span aria-hidden="true" className="size-1.5 rounded-full bg-(--interactive-primary-bg)" />
        )}
      </RadioGroupPrimitive.Indicator>
    </RadioGroupPrimitive.Item>
  )
})
RadioGroupItem.displayName = RadioGroupPrimitive.Item.displayName
export { RadioGroup, RadioGroupItem }
