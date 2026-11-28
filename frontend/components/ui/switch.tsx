'use client'

import * as React from 'react'
import * as SwitchPrimitive from '@radix-ui/react-switch'

import { Spinner } from './spinner'
import { cn } from '@/lib/utils'

export interface SwitchProps
  extends Omit<React.ComponentPropsWithoutRef<typeof SwitchPrimitive.Root>, 'checked' | 'defaultChecked' | 'onCheckedChange'> {
  checked?: boolean
  defaultChecked?: boolean
  onCheckedChange?: (checked: boolean) => void
  isChecked?: boolean
  onToggle?: () => void
  loading?: boolean
  reverse?: boolean
  ariaLabel?: string
  label?: string
  rootClassName?: string
}

const Switch = React.forwardRef<React.ElementRef<typeof SwitchPrimitive.Root>, SwitchProps>(
  (
    {
      checked,
      defaultChecked,
      onCheckedChange,
      isChecked,
      onToggle,
      loading = false,
      reverse = false,
      ariaLabel,
      label,
      className,
      rootClassName,
      disabled,
      id,
      ...props
    },
    ref,
  ) => {
    const generatedId = React.useId()
    const switchId = id ?? generatedId
    const isControlled = checked !== undefined || isChecked !== undefined
    const controlledChecked = checked ?? isChecked

    return (
      <div
        data-slot="switch"
        className={cn('flex items-center gap-3', reverse && 'flex-row-reverse justify-between w-full', className)}
      >
        <SwitchPrimitive.Root
          ref={ref}
          id={switchId}
          checked={isControlled ? controlledChecked : undefined}
          defaultChecked={defaultChecked}
          onCheckedChange={(nextChecked) => {
            onCheckedChange?.(nextChecked)
            onToggle?.()
          }}
          disabled={disabled || loading}
          aria-label={!label ? (ariaLabel ?? props['aria-label'] ?? 'Toggle switch') : undefined}
          aria-labelledby={label ? (props['aria-labelledby'] ?? `${switchId}-label`) : undefined}
          className={cn(
            'peer inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border p-0.5 transition-colors',
            'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
            'disabled:cursor-not-allowed disabled:opacity-50 disabled:pointer-events-none',
            'data-[state=checked]:border-(--interactive-primary-bg) data-[state=checked]:bg-(--interactive-primary-bg)',
            'data-[state=unchecked]:border-(--border-default) data-[state=unchecked]:bg-(--surface-subtle)',
            'data-[disabled]:pointer-events-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50',
            rootClassName,
          )}
          {...props}
        >
          <SwitchPrimitive.Thumb
            className={cn(
              'pointer-events-none block h-[18px] w-[18px] rounded-full bg-white shadow-float transition-transform',
              'data-[state=checked]:translate-x-5 data-[state=unchecked]:translate-x-0',
            )}
          />
        </SwitchPrimitive.Root>
        {loading ? <Spinner className="size-4" /> : null}
        {label ? (
          <label
            id={`${switchId}-label`}
            htmlFor={switchId}
            className="cursor-pointer select-none text-sm text-(--text-soft) hover:text-(--text-default)"
          >
            {label}
          </label>
        ) : null}
      </div>
    )
  },
)

Switch.displayName = 'Switch'

export { Switch }
