"use client"

import * as React from "react"
import { OTPInput, OTPInputContext } from "input-otp"
import { Dot } from '@/components/ui/solar-icons'

import { cn } from "@/lib/utils"
import { Text } from "./text"

const InputOTP = React.forwardRef<
  React.ElementRef<typeof OTPInput>,
  React.ComponentPropsWithoutRef<typeof OTPInput>
>(({ className, containerClassName, ...props }, ref) => (
  <OTPInput
    ref={ref}
    containerClassName={cn(
      "group/otp flex items-center gap-2 has-[:disabled]:opacity-50",
      containerClassName
    )}
    className={cn("disabled:cursor-not-allowed", className)}
    {...props}
  />
))
InputOTP.displayName = "InputOTP"

const InputOTPGroup = React.forwardRef<
  React.ElementRef<"div">,
  React.ComponentPropsWithoutRef<"div">
>(({ className, ...props }, ref) => (
  <div ref={ref} className={cn("flex items-center gap-1.5", className)} {...props} />
))
InputOTPGroup.displayName = "InputOTPGroup"

const InputOTPSlot = React.forwardRef<
  React.ElementRef<"div">,
  React.ComponentPropsWithoutRef<"div"> & { index: number }
>(({ index, className, ...props }, ref) => {
  const inputOTPContext = React.useContext(OTPInputContext)
  const { char, hasFakeCaret } = inputOTPContext.slots[index]

  return (
    <div
      ref={ref}
      data-slot="input-otp-slot"
      className={cn(
        // Separate boxes. Focus is shown on the whole field (all slots darken)
        // and the caret marks the insertion point; input-otp always inserts at
        // the end, so highlighting a single clicked slot would be misleading.
        "relative flex size-10 items-center justify-center rounded-md border border-(--border-default) bg-(--surface-bg) text-(--text-default) text-numeric text-base transition-colors duration-150 group-focus-within/otp:border-(--border-strong)",
        className
      )}
      {...props}
    >
      {char}
      {hasFakeCaret && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <div className="h-4 w-px bg-(--text-default) motion-safe:animate-caret-blink" />
        </div>
      )}
    </div>
  )
})
InputOTPSlot.displayName = "InputOTPSlot"

const InputOTPSeparator = React.forwardRef<
  React.ElementRef<"div">,
  React.ComponentPropsWithoutRef<"div">
>(({ ...props }, ref) => (
  <div ref={ref} role="separator" {...props}>
    <Dot />
  </div>
))
InputOTPSeparator.displayName = "InputOTPSeparator"

/* ── OtpInput (Merged standalone OTP component) ─────────────────────────── */

export interface OtpInputProps {
  length?: number
  onComplete?: (code: string) => void
  error?: boolean
  errorMessage?: React.ReactNode
  disabled?: boolean
  autoFocus?: boolean
  className?: string
}

export function OtpInput({
  length = 4,
  onComplete,
  error = false,
  errorMessage,
  disabled = false,
  autoFocus = false,
  className,
}: OtpInputProps) {
  const [values, setValues] = React.useState<string[]>(Array(length).fill(''))
  const refs = React.useRef<Array<HTMLInputElement | null>>(Array(length).fill(null))

  const updateValues = React.useCallback(
    (next: string[]) => {
      setValues(next)
      if (next.every((v) => v !== '') && onComplete) {
        onComplete(next.join(''))
      }
    },
    [onComplete]
  )

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>, idx: number) => {
    if (disabled) return
    const raw = e.target.value.replace(/\D/g, '')
    if (!raw) return
    const char = raw.slice(-1)
    const next = [...values]
    next[idx] = char
    updateValues(next)
    if (idx < length - 1) refs.current[idx + 1]?.focus()
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>, idx: number) => {
    if (disabled) return
    if (e.key === 'Backspace') {
      e.preventDefault()
      const next = [...values]
      if (values[idx]) {
        next[idx] = ''
        updateValues(next)
      } else if (idx > 0) {
        next[idx - 1] = ''
        updateValues(next)
        refs.current[idx - 1]?.focus()
      }
    } else if (e.key === 'ArrowLeft' && idx > 0) {
      refs.current[idx - 1]?.focus()
    } else if (e.key === 'ArrowRight' && idx < length - 1) {
      refs.current[idx + 1]?.focus()
    }
  }

  const handlePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    e.preventDefault()
    if (disabled) return
    const pasted = e.clipboardData.getData('text').replace(/\D/g, '').slice(0, length)
    if (!pasted) return
    const next = Array(length).fill('')
    for (let i = 0; i < pasted.length; i++) {
      next[i] = pasted[i]
    }
    updateValues(next)
    const nextFocus = Math.min(pasted.length, length - 1)
    refs.current[nextFocus]?.focus()
  }

  return (
    <div className={cn('flex flex-col gap-2', className)}>
      <div className="flex items-center gap-2">
        {values.map((v, i) => (
          <input
            key={i}
            ref={(el) => {
              refs.current[i] = el
            }}
            type="text"
            inputMode="numeric"
            pattern="[0-9]*"
            maxLength={1}
            value={v}
            disabled={disabled}
            autoFocus={autoFocus && i === 0}
            aria-label={`Digit ${i + 1} of ${length}`}
            aria-invalid={error || undefined}
            onChange={(e) => handleChange(e, i)}
            onKeyDown={(e) => handleKeyDown(e, i)}
            onPaste={handlePaste}
            className={cn(
              'size-10 rounded-md border text-center text-numeric text-base text-(--text-default) transition-[border-color,box-shadow]',
              'bg-(--surface-bg) focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20',
              error
                ? 'border-(--danger-border) focus-visible:border-(--danger-border) focus-visible:ring-(--danger-solid)/20'
                : 'border-(--border-default)',
              disabled && 'opacity-50 cursor-not-allowed'
            )}
          />
        ))}
      </div>
      {error && errorMessage && (
        <Text as="div" role="alert" size="xs" weight="medium" tone="danger">
          {errorMessage}
        </Text>
      )}
    </div>
  )
}

export { InputOTP, InputOTPGroup, InputOTPSlot, InputOTPSeparator }
