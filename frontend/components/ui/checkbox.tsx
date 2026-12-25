'use client'

import * as React from 'react'
import * as CheckboxPrimitive from '@radix-ui/react-checkbox'
import { Check, Minus } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { useFieldControl } from './input'

export interface CheckboxProps
  extends React.ComponentPropsWithoutRef<typeof CheckboxPrimitive.Root> {
  /** Optional custom indicator icon. */
  icon?: React.ReactNode
  /** Selection indicator: checkmark, filled centre dot, or none (the filled box alone). Defaults to "check". */
  indicator?: 'check' | 'dot' | 'none'
}

const Checkbox = React.forwardRef<
  React.ElementRef<typeof CheckboxPrimitive.Root>,
  CheckboxProps
>(({ className, icon, indicator = 'check', id, ...props }, ref) => {
  const { id: controlId } = useFieldControl(id)
  return (
    <CheckboxPrimitive.Root
      ref={ref}
      id={controlId}
      data-slot="checkbox"
      className={cn(
        'group peer inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border border-(--border-default) bg-(--surface-bg) shadow-none transition-[background-color,border-color,color] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        'disabled:cursor-not-allowed disabled:opacity-50 disabled:pointer-events-none',
        'data-[state=checked]:border-(--interactive-primary-bg) data-[state=checked]:bg-(--interactive-primary-bg) data-[state=checked]:text-(--interactive-primary-text)',
        'data-[state=indeterminate]:border-(--interactive-primary-bg) data-[state=indeterminate]:bg-(--interactive-primary-bg) data-[state=indeterminate]:text-(--interactive-primary-text)',
        className
      )}
      {...props}
    >
      <CheckboxPrimitive.Indicator className="flex items-center justify-center text-current animate-in zoom-in-75 duration-100 motion-reduce:animate-none">
        {icon ? (
          icon
        ) : indicator === 'none' ? null : indicator === 'dot' ? (
          <>
            <span aria-hidden="true" className="size-1.5 rounded-full bg-current group-data-[state=indeterminate]:hidden" />
            <Minus className="size-3 text-current stroke-[3] hidden group-data-[state=indeterminate]:block" />
          </>
        ) : (
          <>
            <Check className="size-3 text-current stroke-[3] group-data-[state=indeterminate]:hidden" />
            <Minus className="size-3 text-current stroke-[3] hidden group-data-[state=indeterminate]:block" />
          </>
        )}
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  )
})

Checkbox.displayName = CheckboxPrimitive.Root.displayName

export { Checkbox }
