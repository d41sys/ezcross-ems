'use client'

import * as React from 'react'
import * as SliderPrimitive from '@radix-ui/react-slider'

import { cn } from '@/lib/utils'
import { Text } from './text'

export interface SliderProps {
  value?: number
  defaultValue?: number
  onChange?: (value: number) => void
  min?: number
  max?: number
  step?: number
  label?: string
  showValue?: boolean
  disabled?: boolean
  className?: string
  style?: React.CSSProperties
  'aria-labelledby'?: string
}

const Slider = React.forwardRef<HTMLDivElement, SliderProps>(
  (
    {
      value,
      defaultValue = 0,
      onChange,
      label,
      showValue = false,
      disabled = false,
      className,
      style,
      'aria-labelledby': ariaLabelledBy,
      min = 0,
      max = 100,
      step = 1,
    },
    ref,
  ) => {
    const isControlled = value !== undefined
    const [internalValue, setInternalValue] = React.useState<number>(defaultValue)
    const activeValue = isControlled ? value : internalValue

    const handleValueChange = (nextValue: number[]) => {
      const next = nextValue[0] ?? activeValue
      if (!isControlled) {
        setInternalValue(next)
      }
      onChange?.(next)
    }

    return (
      <div
        ref={ref}
        data-slot="slider"
        data-disabled={disabled || undefined}
        style={style}
        className={cn('w-full space-y-1.5', disabled && 'opacity-50', className)}
      >
        {(label || showValue) && (
          <div className="flex items-center justify-between">
            {label ? (
              <Text as="span" size="sm" weight="medium" tone="soft">
                {label}
              </Text>
            ) : null}
            {showValue ? (
              <Text as="span" mono size="sm" tone="soft">
                {activeValue}
              </Text>
            ) : null}
          </div>
        )}
        <SliderPrimitive.Root
          value={[activeValue]}
          min={min}
          max={max}
          step={step}
          disabled={disabled}
          onValueChange={handleValueChange}
          className="relative flex w-full touch-none select-none items-center py-2 cursor-pointer"
        >
          <SliderPrimitive.Track
            data-slot="slider-track"
            className="relative h-2 w-full grow overflow-hidden rounded-full bg-(--surface-subtle)"
          >
            <SliderPrimitive.Range
              data-slot="slider-fill"
              className="absolute h-full bg-(--interactive-primary-bg)"
            />
          </SliderPrimitive.Track>
          <SliderPrimitive.Thumb
            aria-label="Slider thumb"
            className="block size-5 cursor-grab rounded-full border-2 border-(--interactive-primary-bg) bg-(--surface-bg) transition-transform active:cursor-grabbing focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50"
          />
        </SliderPrimitive.Root>
        <input
          type="range"
          value={activeValue}
          min={min}
          max={max}
          step={step}
          disabled={disabled}
          aria-label={label}
          aria-labelledby={ariaLabelledBy}
          tabIndex={-1}
          onChange={(event) => {
            const next = Number(event.target.value)
            if (!isControlled) {
              setInternalValue(next)
            }
            onChange?.(next)
          }}
          className="sr-only"
        />
      </div>
    )
  },
)

Slider.displayName = 'Slider'

export { Slider }
