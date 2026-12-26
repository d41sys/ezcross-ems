'use client'

import * as React from 'react'
import * as LabelPrimitive from '@radix-ui/react-label'
import { Eye, EyeOff, Minus, Plus } from '@/components/ui/solar-icons'
import { cva, type VariantProps } from 'class-variance-authority'

import { Button } from './button'
import { Separator } from './separator'
import { Text } from './text'
import { cn } from '@/lib/utils'

/* ── Field anatomy (label, description, error, groups) ───────────────────── */

function FieldSet({ className, ...props }: React.ComponentProps<"fieldset">) {
  return (
    <fieldset
      data-slot="field-set"
      className={cn("flex flex-col gap-4 border-none p-0 m-0", className)}
      {...props}
    />
  )
}

function FieldLegend({
  className,
  variant = "legend",
  ...props
}: React.ComponentProps<"legend"> & { variant?: "legend" | "label" }) {
  return (
    <legend
      data-slot="field-legend"
      data-variant={variant}
      className={cn(
        "text-eyebrow text-(--text-muted) mb-1",
        variant === "label" && "text-sm font-medium text-(--text-default)",
        className
      )}
      {...props}
    />
  )
}

function FieldGroup({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-group"
      className={cn("flex w-full flex-col gap-5", className)}
      {...props}
    />
  )
}

type Register = (id: string) => () => void

/** How a control tells the `Field` around it that it is there. */
const FieldRegisterContext = React.createContext<Register | null>(null)
/** The control that the Field's label names, and how a label without one offers itself as the group's name. */
const FieldLabelContext = React.createContext<{ controlId?: string; register: Register } | null>(null)

/** Ids of the mounted parts, in the order they were mounted. */
function useMountedIds() {
  const [ids, setIds] = React.useState<readonly string[]>([])
  const register = React.useCallback<Register>((id) => {
    setIds((current) => [...current, id])
    return () => setIds((current) => current.filter((item) => item !== id))
  }, [])
  return [ids, register] as const
}

/** The id of a control: the given one, else its own. Inside a `Field`, the label of the field finds it by this id. */
export function useFieldControl(id?: string) {
  const generatedId = React.useId()
  const controlId = id ?? generatedId
  const register = React.useContext(FieldRegisterContext)
  React.useEffect(() => register?.(controlId), [register, controlId])
  return { id: controlId, inField: register !== null }
}

const fieldVariants = cva(
  // min-w-0: in a grid, a long value in the control must not widen the column past the card.
  "group/field data-[invalid=true]:text-(--danger-foreground) flex w-full min-w-0 gap-2",
  {
    variants: {
      orientation: {
        vertical: "flex-col",
        horizontal:
          "flex-row items-center justify-between [&>[data-slot=field-label]]:flex-1",
        responsive:
          "flex-col sm:flex-row sm:items-center sm:justify-between [&>[data-slot=field-label]]:flex-1",
      },
    },
    defaultVariants: {
      orientation: "vertical",
    },
  }
)

/**
 * A label and what it belongs to. With one control the label names it, and clicking the label goes to it.
 * With several (a group of checkboxes) it names the group instead: tied to the first, a click on the
 * heading would switch that one.
 */
function Field({
  className,
  orientation = "vertical",
  ...props
}: React.ComponentProps<"div"> & VariantProps<typeof fieldVariants>) {
  const [controls, registerControl] = useMountedIds()
  const [labels, registerLabel] = useMountedIds()
  const controlId = controls.length === 1 ? controls[0] : undefined
  const label = React.useMemo(() => ({ controlId, register: registerLabel }), [controlId, registerLabel])
  return (
    <FieldRegisterContext.Provider value={registerControl}>
      <FieldLabelContext.Provider value={label}>
        <div
          data-slot="field"
          role="group"
          aria-labelledby={controls.length > 1 ? labels[0] : undefined}
          className={cn(fieldVariants({ orientation }), className)}
          {...props}
        />
      </FieldLabelContext.Provider>
    </FieldRegisterContext.Provider>
  )
}

function FieldContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-content"
      className={cn("flex flex-col gap-1.5 leading-none", className)}
      {...props}
    />
  )
}

const FieldLabel = React.forwardRef<
  React.ElementRef<typeof LabelPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof LabelPrimitive.Root>
>(({ className, htmlFor, id, ...props }, ref) => {
  const generatedId = React.useId()
  const labelId = id ?? generatedId
  const field = React.useContext(FieldLabelContext)
  const register = htmlFor ? undefined : field?.register
  React.useEffect(() => register?.(labelId), [register, labelId])
  return (
    <LabelPrimitive.Root
      ref={ref}
      id={labelId}
      htmlFor={htmlFor ?? field?.controlId}
      data-slot="field-label"
      className={cn(
        "text-sm font-medium leading-none text-(--text-default) peer-disabled:cursor-not-allowed peer-disabled:opacity-50 select-none",
        className
      )}
      {...props}
    />
  )
})
FieldLabel.displayName = "FieldLabel"

function FieldTitle({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-title"
      className={cn("text-sm font-medium leading-none text-(--text-default)", className)}
      {...props}
    />
  )
}

function FieldDescription({ className, ...props }: React.ComponentProps<"p">) {
  return (
    <Text
      as="p"
      variant="caption"
      data-slot="field-description"
      className={cn("leading-relaxed", className)}
      {...props}
    />
  )
}

function FieldSeparator({
  children,
  className,
  ...props
}: React.ComponentProps<"div"> & {
  children?: React.ReactNode
}) {
  return (
    <div
      data-slot="field-separator"
      className={cn("relative my-2 flex items-center justify-center", className)}
      {...props}
    >
      <Separator className="absolute inset-0 m-auto" />
      {children && (
        <Text as="span" variant="caption" className="bg-background relative px-2">
          {children}
        </Text>
      )}
    </div>
  )
}

function FieldError({
  className,
  children,
  errors,
  ...props
}: React.ComponentProps<"div"> & {
  errors?: Array<{ message?: string } | undefined>
}) {
  const content = React.useMemo(() => {
    if (children) return children
    if (!errors?.length) return null
    return (
      <ul className="list-disc pl-4 space-y-1">
        {errors.map((error, i) => (
          <li key={i}>{error?.message}</li>
        ))}
      </ul>
    )
  }, [children, errors])

  if (!content) return null

  return (
    <div
      role="alert"
      data-slot="field-error"
      className={cn("text-xs font-medium text-(--danger-foreground)", className)}
      {...props}
    >
      {content}
    </div>
  )
}

/* ── Input ───────────────────────────────────────────────────────────────── */

/**
 * Buttons inside a field (stepper, password toggle, InputGroupButton) sit ~6px inside the
 * field's `--radius-md` edge; their hover/active box keeps the corners concentric.
 */
const INNER_CONTROL_RADIUS = 'rounded-[calc(var(--radius-md)-4px)]'
/** The 44px field insets its buttons 6px (1px border + 5px), so their corner is tighter. */
const INNER_CONTROL_RADIUS_LG = 'rounded-[calc(var(--radius-md)-6px)]'

const inputVariants = cva(
  'flex w-full rounded-md border border-(--border-default) bg-(--surface-bg) text-(--text-default) transition-[border-color,box-shadow] placeholder:text-(--text-muted) file:border-0 file:bg-transparent file:text-sm file:font-medium focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20 disabled:cursor-not-allowed disabled:opacity-50 [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none',
  {
    variants: {
      inputSize: {
        // 28px, the control height of DESIGN.md; only lg is taller.
        sm: 'h-7 px-2.5 text-xs',
        default: 'h-7 px-2.5 text-sm',
        md: 'h-7 px-2.5 text-sm',
        lg: 'h-11 px-3.5 text-base',
      },
    },
    defaultVariants: {
      inputSize: 'default',
    },
  }
)

const INPUT_ERROR_CLASS =
  'border-(--danger-border) focus-visible:border-(--danger-border) focus-visible:ring-(--danger-solid)/20'

export interface InputProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size'>,
    VariantProps<typeof inputVariants> {
  /** Enables − / + stepper buttons for numeric inputs */
  stepper?: boolean
  /** Unit label appended to numeric stepper (e.g. "kW", "kWh", "€/MWh") */
  unit?: string
  /** Enables password reveal toggle. Defaults to true for type="password". */
  revealToggle?: boolean
  /** Parsed numeric value callback for the number stepper */
  onValueChange?: (value: number) => void
  label?: string
  error?: string
  hint?: string
}

const Input = React.forwardRef<HTMLInputElement, InputProps>(
  (
    {
      label,
      error,
      hint,
      className,
      id,
      type = 'text',
      inputSize = 'default',
      stepper = false,
      unit,
      revealToggle = true,
      min,
      max,
      step = 1,
      value,
      defaultValue,
      onChange,
      onValueChange,
      disabled,
      ...props
    },
    ref
  ) => {
    const { id: inputId } = useFieldControl(id)
    const errorId = error ? `${inputId}-error` : undefined
    const hintId = hint ? `${inputId}-hint` : undefined
    const describedBy = [hintId, errorId].filter(Boolean).join(' ')
    const ariaInvalid = props['aria-invalid']
    const isInvalid = ariaInvalid === true || ariaInvalid === 'true' || Boolean(error)
    const innerRadius = inputSize === 'lg' ? INNER_CONTROL_RADIUS_LG : INNER_CONTROL_RADIUS

    const [showPassword, setShowPassword] = React.useState(false)

    // Internal value tracking for stepper
    const isControlled = value !== undefined
    const [internalValue, setInternalValue] = React.useState<number>(() => {
      if (defaultValue !== undefined) return Number(defaultValue)
      if (value !== undefined) return Number(value)
      return 0
    })
    const numericValue = isControlled ? Number(value ?? 0) : internalValue

    const minNum = min !== undefined ? Number(min) : undefined
    const maxNum = max !== undefined ? Number(max) : undefined
    const stepNum = Number(step) || 1

    const handleStep = (delta: number) => {
      if (disabled) return
      let next = numericValue + delta
      if (minNum !== undefined && next < minNum) next = minNum
      if (maxNum !== undefined && next > maxNum) next = maxNum

      if (!isControlled) {
        setInternalValue(next)
      }
      onValueChange?.(next)

      if (onChange) {
        const syntheticEvent = {
          target: { value: String(next), name: props.name, id: inputId },
          currentTarget: { value: String(next), name: props.name, id: inputId },
        } as React.ChangeEvent<HTMLInputElement>
        onChange(syntheticEvent)
      }
    }

    const canDecrement = minNum === undefined || numericValue > minNum
    const canIncrement = maxNum === undefined || numericValue < maxNum

    const baseInputClasses = cn(
      inputVariants({ inputSize }),
      isInvalid && INPUT_ERROR_CLASS,
      type === 'password' && revealToggle && (inputSize === 'lg' ? 'pr-11' : 'pr-8'),
      className
    )

    // Render stepper layout for type="number" with stepper
    const renderControl = () => {
      if (type === 'number' && stepper) {
        const sizeContainer =
          inputSize === 'lg' ? 'h-11 p-[5px]' : 'h-7 p-[3px]'
        const buttonSize =
          inputSize === 'lg' ? 'size-8' : 'size-5'
        const iconSize =
          inputSize === 'sm' ? 'size-3' : inputSize === 'lg' ? 'size-4.5' : 'size-3.5'

        return (
          <div
            data-slot="input-stepper"
            className={cn(
              'inline-flex w-full items-center rounded-md border border-(--border-default) bg-(--surface-bg) gap-1 transition-[border-color,box-shadow]',
              'focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/20',
              isInvalid && INPUT_ERROR_CLASS,
              disabled && 'opacity-50 cursor-not-allowed',
              sizeContainer,
              className
            )}
          >
            <Button
              type="button"
              variant="ghost"
              size="icon"
              data-slot="button"
              aria-label="Decrease"
              disabled={disabled || !canDecrement}
              onClick={() => handleStep(-stepNum)}
              className={cn(
                buttonSize,
                innerRadius,
                'p-0 text-(--text-muted) hover:text-(--text-default) shrink-0'
              )}
            >
              <Minus className={iconSize} />
            </Button>
            <input
              ref={ref}
              id={inputId}
              type="number"
              min={min}
              max={max}
              step={step}
              value={isControlled ? value : numericValue}
              onChange={(e) => {
                const next = Number(e.target.value)
                if (!isControlled) setInternalValue(next)
                onValueChange?.(next)
                onChange?.(e)
              }}
              disabled={disabled}
              data-slot="input"
              data-invalid={isInvalid || undefined}
              aria-invalid={isInvalid || undefined}
              aria-describedby={describedBy || undefined}
              className={cn(
                'min-w-0 flex-1 border-0 bg-transparent px-2 text-center text-numeric text-sm text-(--text-default) outline-none focus:outline-none focus:ring-0 [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none'
              )}
              {...props}
            />
            {unit && (
              <Text as="span" mono tone="muted" size="xs" className="pr-2 select-none shrink-0">
                {unit}
              </Text>
            )}
            <Button
              type="button"
              variant="ghost"
              size="icon"
              data-slot="button"
              aria-label="Increase"
              disabled={disabled || !canIncrement}
              onClick={() => handleStep(stepNum)}
              className={cn(
                buttonSize,
                innerRadius,
                'p-0 text-(--text-muted) hover:text-(--text-default) shrink-0'
              )}
            >
              <Plus className={iconSize} />
            </Button>
          </div>
        )
      }

      if (type === 'password' && revealToggle) {
        return (
          <div className="relative w-full">
            <input
              ref={ref}
              id={inputId}
              type={showPassword ? 'text' : 'password'}
              data-slot="input"
              data-invalid={isInvalid || undefined}
              aria-invalid={isInvalid || undefined}
              aria-describedby={describedBy || undefined}
              disabled={disabled}
              className={baseInputClasses}
              value={value}
              defaultValue={defaultValue}
              onChange={onChange}
              {...props}
            />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={showPassword ? 'Hide password' : 'Show password'}
              onClick={() => setShowPassword((prev) => !prev)}
              disabled={disabled}
              className={cn(
                'absolute p-0 text-(--text-muted) hover:text-(--text-default) focus-visible:ring-1 focus-visible:ring-offset-0',
                inputSize === 'lg' ? 'top-1.5 right-1.5 size-8' : 'top-1 right-1 size-5',
                innerRadius
              )}
            >
              {showPassword ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
            </Button>
          </div>
        )
      }

      return (
        <input
          ref={ref}
          id={inputId}
          type={type}
          data-slot="input"
          data-invalid={isInvalid || undefined}
          aria-invalid={isInvalid || undefined}
          aria-describedby={describedBy || undefined}
          disabled={disabled}
          className={baseInputClasses}
          value={value}
          defaultValue={defaultValue}
          onChange={onChange}
          min={min}
          max={max}
          step={step}
          {...props}
        />
      )
    }

    if (!label && !hint && !error) {
      return renderControl()
    }

    return (
      <Field data-slot="field" data-invalid={isInvalid || undefined}>
        {label ? <FieldLabel htmlFor={inputId}>{label}</FieldLabel> : null}
        <div data-slot="field-content" className="flex flex-col gap-1.5">
          {renderControl()}
          {hint ? <FieldDescription id={hintId}>{hint}</FieldDescription> : null}
          {error ? <FieldError id={errorId}>{error}</FieldError> : null}
        </div>
      </Field>
    )
  }
)
Input.displayName = 'Input'

/* ── Textarea ────────────────────────────────────────────────────────────── */

const TEXTAREA_BASE_CLASS =
  'flex min-h-[80px] w-full rounded-md border border-(--border-default) bg-(--surface-bg) px-3 py-2 text-sm text-(--text-default) transition-[border-color,box-shadow] placeholder:text-(--text-muted) focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20 disabled:cursor-not-allowed disabled:opacity-50'

export interface TextareaProps
  extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string
  error?: string
  hint?: string
}

const Textarea = React.forwardRef<HTMLTextAreaElement, TextareaProps>(
  ({ label, error, hint, className, id, rows = 4, ...props }, ref) => {
    const generatedId = React.useId()
    const textareaId = id ?? generatedId
    const errorId = error ? `${textareaId}-error` : undefined
    const hintId = hint ? `${textareaId}-hint` : undefined
    const describedBy = [hintId, errorId].filter(Boolean).join(' ')
    const ariaInvalid = props['aria-invalid']
    const isInvalid = ariaInvalid === true || ariaInvalid === 'true' || Boolean(error)
    const textareaClassName = cn(
      TEXTAREA_BASE_CLASS,
      isInvalid && INPUT_ERROR_CLASS,
      className
    )

    if (!label && !hint && !error) {
      return (
        <textarea
          ref={ref}
          id={textareaId}
          data-slot="textarea"
          data-invalid={isInvalid || undefined}
          aria-invalid={isInvalid || undefined}
          className={textareaClassName}
          rows={rows}
          {...props}
        />
      )
    }

    return (
      <Field data-slot="field" data-invalid={isInvalid || undefined}>
        {label ? <FieldLabel htmlFor={textareaId}>{label}</FieldLabel> : null}
        <div data-slot="field-content" className="flex flex-col gap-1.5">
          <textarea
            ref={ref}
            id={textareaId}
            data-slot="textarea"
            aria-invalid={isInvalid || undefined}
            aria-describedby={describedBy || undefined}
            className={textareaClassName}
            rows={rows}
            {...props}
          />
          {hint ? <FieldDescription id={hintId}>{hint}</FieldDescription> : null}
          {error ? <FieldError id={errorId}>{error}</FieldError> : null}
        </div>
      </Field>
    )
  }
)
Textarea.displayName = 'Textarea'

/* ── InputGroup ──────────────────────────────────────────────────────────── */

function InputGroup({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="input-group"
      role="group"
      className={cn(
        'group/input-group relative flex w-full items-center rounded-md border border-(--border-default) bg-(--surface-bg) text-(--text-default) outline-none transition-[border-color,box-shadow]',
        'h-7 has-[>textarea]:h-auto',
        'has-[>[data-align=inline-start]]:[&>input]:pl-2',
        'has-[>[data-align=inline-end]]:[&>input]:pr-2',
        'has-[>[data-align=block-start]]:h-auto has-[>[data-align=block-start]]:flex-col has-[>[data-align=block-start]]:[&>input]:pb-3',
        'has-[>[data-align=block-end]]:h-auto has-[>[data-align=block-end]]:flex-col has-[>[data-align=block-end]]:[&>input]:pt-3',
        'has-[[data-slot=input-group-control]:focus-visible]:border-ring has-[[data-slot=input-group-control]:focus-visible]:ring-[3px] has-[[data-slot=input-group-control]:focus-visible]:ring-ring/20',
        'has-[[data-slot][aria-invalid=true]]:border-(--danger-border) has-[[data-slot][aria-invalid=true]]:ring-2 has-[[data-slot][aria-invalid=true]]:ring-(--danger-solid)/20',
        className
      )}
      {...props}
    />
  )
}

const inputGroupAddonVariants = cva(
  "text-(--text-muted) flex h-auto cursor-text select-none items-center justify-center gap-2 py-0 text-sm font-medium group-data-[disabled=true]/input-group:opacity-50 [&>kbd]:rounded-[3px] [&>svg:not([class*='size-'])]:size-4",
  {
    variants: {
      align: {
        'inline-start': 'order-first pl-3 has-[>kbd]:pl-[3px] has-[>button]:pl-[3px]',
        'inline-end': 'order-last pr-3 has-[>kbd]:pr-[3px] has-[>button]:pr-[3px]',
        'block-start': 'order-first w-full justify-start px-3 pt-3',
        'block-end': 'order-last w-full justify-start px-3 pb-3',
      },
    },
    defaultVariants: {
      align: 'inline-start',
    },
  }
)

function InputGroupAddon({
  className,
  align = 'inline-start',
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof inputGroupAddonVariants>) {
  return (
    <div
      data-slot="input-group-addon"
      data-align={align}
      className={cn(inputGroupAddonVariants({ align }), className)}
      {...props}
    />
  )
}

const inputGroupButtonVariants = cva(['flex items-center gap-2 text-sm shadow-none', INNER_CONTROL_RADIUS], {
  variants: {
    size: {
      xs: 'h-6 gap-1 px-2 text-xs',
      sm: 'h-7 gap-1.5 px-2.5 text-xs',
      icon: 'size-7 p-0',
    },
  },
  defaultVariants: {
    size: 'xs',
  },
})

function InputGroupButton({
  className,
  type = 'button',
  variant = 'ghost',
  size = 'xs',
  ...props
}: Omit<React.ComponentProps<typeof Button>, 'size'> &
  VariantProps<typeof inputGroupButtonVariants>) {
  return (
    <Button
      type={type}
      variant={variant}
      className={cn(inputGroupButtonVariants({ size }), className)}
      {...props}
    />
  )
}

function InputGroupText({ className, ...props }: React.ComponentProps<'span'>) {
  return (
    <Text
      as="span"
      data-slot="input-group-text"
      tone="muted"
      className={cn(
        'text-sm select-none',
        className
      )}
      {...props}
    />
  )
}

function InputGroupInput({ className, ...props }: React.ComponentProps<'input'>) {
  return (
    <input
      data-slot="input-group-control"
      className={cn(
        'flex-1 rounded-none border-0 bg-transparent px-3 py-2 text-sm text-(--text-default) placeholder:text-(--text-muted) outline-none focus:outline-none focus:ring-0',
        className
      )}
      {...props}
    />
  )
}

function InputGroupTextarea({ className, ...props }: React.ComponentProps<'textarea'>) {
  return (
    <textarea
      data-slot="input-group-control"
      className={cn(
        'flex-1 resize-none rounded-none border-0 bg-transparent px-3 py-2 text-sm text-(--text-default) placeholder:text-(--text-muted) outline-none focus:outline-none focus:ring-0',
        className
      )}
      {...props}
    />
  )
}

export {
  Input,
  Textarea,
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupText,
  InputGroupInput,
  InputGroupTextarea,
  Field,
  FieldLabel,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLegend,
  FieldSeparator,
  FieldSet,
  FieldContent,
  FieldTitle,
}
