'use client'

import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'

import {
  Field,
  FieldLabel,
  FieldError,
  FieldDescription,
  FieldGroup,
  FieldSet,
  FieldLegend,
} from './input'
import { Button, type ButtonProps } from './button'
import { Text } from './text'
import { cn } from '@/lib/utils'

// ── Form pending context ─────────────────────────────────────────────────────

const FormPendingContext = React.createContext<boolean>(false)

/** Read the enclosing Form's pending state. Returns `false` outside a Form. */
export function useFormPending(): boolean {
  return React.useContext(FormPendingContext)
}

// ── shadcn-compatible form anatomy ────────────────────────────────────────────

// FormItem owns the control id; FormLabel points at it and FormControl hands
// it to its single child (or adopts the child's own id), so
// <FormLabel>…</FormLabel><FormControl><Input/></FormControl> is associated
// without callers wiring htmlFor/id by hand.
interface FormItemContextValue {
  controlId: string
  setControlId: (id: string) => void
}

const FormItemContext = React.createContext<FormItemContextValue | null>(null)

function FormItem(props: React.ComponentProps<typeof Field>) {
  const generatedId = `form-item-${React.useId()}`
  const [controlId, setControlId] = React.useState(generatedId)
  const value = React.useMemo(() => ({ controlId, setControlId }), [controlId])
  return (
    <FormItemContext.Provider value={value}>
      <Field {...props} />
    </FormItemContext.Provider>
  )
}

const FormLabel = React.forwardRef<
  React.ElementRef<typeof FieldLabel>,
  React.ComponentPropsWithoutRef<typeof FieldLabel>
>(({ htmlFor, ...props }, ref) => {
  const item = React.useContext(FormItemContext)
  return <FieldLabel ref={ref} htmlFor={htmlFor ?? item?.controlId} {...props} />
})
FormLabel.displayName = 'FormLabel'

function FormControl({ children, className, ...props }: React.ComponentProps<'div'>) {
  const item = React.useContext(FormItemContext)
  const child =
    React.Children.count(children) === 1 && React.isValidElement<{ id?: string }>(children) ? children : null
  const ownId = child?.props.id
  const setControlId = item?.setControlId

  React.useEffect(() => {
    if (setControlId && ownId) setControlId(ownId)
  }, [setControlId, ownId])

  return (
    <div data-slot="form-control" className={cn('w-full', className)} {...props}>
      {child && item && !ownId ? React.cloneElement(child, { id: item.controlId }) : children}
    </div>
  )
}
const FormMessage = FieldError
const FormDescription = FieldDescription

// ── Form Component ────────────────────────────────────────────────────────────

export interface FormProps
  extends Omit<React.FormHTMLAttributes<HTMLFormElement>, 'onSubmit'> {
  onSubmit?: (e: React.FormEvent<HTMLFormElement>) => void | Promise<void>
  /** Form layout: stack (single column) or grid (responsive 2-column) */
  layout?: 'stack' | 'grid'
  /** Enclose the form in its own bordered surface (off by default: forms usually sit inside a Card or Dialog). */
  card?: boolean
}

export const Form = React.forwardRef<HTMLFormElement, FormProps>(
  (
    {
      onSubmit,
      className,
      children,
      layout = 'stack',
      card = false,
      ...props
    },
    ref
  ) => {
    const [isPending, startTransition] = React.useTransition()

    const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
      e.preventDefault()
      if (!onSubmit) return

      startTransition(async () => {
        await onSubmit(e)
      })
    }

    return (
      <FormPendingContext.Provider value={isPending}>
        <form
          ref={ref}
          onSubmit={handleSubmit}
          noValidate
          data-slot="form"
          data-layout={layout}
          className={cn(
            'w-full bg-(--surface-bg) text-(--text-default)',
            card && 'rounded-lg border border-(--border-subtle) p-6',
            layout === 'grid'
              ? 'grid grid-cols-1 md:grid-cols-2 gap-5'
              : 'flex flex-col gap-5',
            className
          )}
          {...props}
        >
          {children}
        </form>
      </FormPendingContext.Provider>
    )
  }
)
Form.displayName = 'Form'

// ── FormActions / FormFooter ──────────────────────────────────────────────────

export interface FormActionsProps extends React.ComponentProps<'div'> {
  align?: 'right' | 'between' | 'left'
}

export function FormActions({
  className,
  align = 'right',
  children,
  ...props
}: FormActionsProps) {
  return (
    <div
      data-slot="form-actions"
      className={cn(
        'mt-2 pt-4 border-t border-(--border-subtle) flex items-center gap-3 col-span-full',
        align === 'right' && 'justify-end',
        align === 'between' && 'justify-between',
        align === 'left' && 'justify-start',
        className
      )}
      {...props}
    >
      {children}
    </div>
  )
}

// ── FormSubmitButton ──────────────────────────────────────────────────────────

export interface FormSubmitButtonProps extends ButtonProps {
  pendingChildren?: React.ReactNode
}

export const FormSubmitButton = React.forwardRef<
  HTMLButtonElement,
  FormSubmitButtonProps
>(
  (
    {
      pendingChildren,
      disabled,
      children,
      className,
      ...props
    },
    ref
  ) => {
    const isPending = useFormPending()

    return (
      <Button
        ref={ref}
        type="submit"
        disabled={disabled || isPending}
        loading={isPending}
        className={cn('min-w-24', className)}
        {...props}
      >
        {isPending && pendingChildren ? pendingChildren : children}
      </Button>
    )
  }
)
FormSubmitButton.displayName = 'FormSubmitButton'

// ── FormField ─────────────────────────────────────────────────────────────────

export interface FormFieldProps {
  name?: string
  label?: string
  error?: string
  description?: string
  required?: boolean
  className?: string
  children: React.ReactNode
}

/**
 * Label + control + description/error. The control gets `id="field-<name>"`
 * (unless it sets its own), `aria-invalid` and `aria-describedby`, so the
 * label and messages are programmatically associated.
 */
export const FormField = React.forwardRef<HTMLDivElement, FormFieldProps>(
  ({ name, label, error, description, required, className, children }, ref) => {
    const generatedId = React.useId()
    const fieldId = name ? `field-${name}` : generatedId
    const child = React.Children.count(children) === 1 && React.isValidElement<{ id?: string }>(children) ? children : null
    const controlId = child?.props.id ?? fieldId
    const descriptionId = description && !error ? `${controlId}-description` : undefined
    const errorId = error ? `${controlId}-error` : undefined
    const describedBy = [descriptionId, errorId].filter(Boolean).join(' ') || undefined

    return (
      <FormItem ref={ref} className={className} data-invalid={error ? true : undefined}>
        {label && (
          <FormLabel htmlFor={controlId}>
            {label}
            {required && <Text as="span" tone="danger" className="ml-0.5">*</Text>}
          </FormLabel>
        )}
        {child ? (
          <Slot id={controlId} aria-invalid={error ? true : undefined} aria-describedby={describedBy}>
            {child}
          </Slot>
        ) : (
          <FormControl>{children}</FormControl>
        )}
        {descriptionId && <FormDescription id={descriptionId}>{description}</FormDescription>}
        {errorId && <FormMessage id={errorId}>{error}</FormMessage>}
      </FormItem>
    )
  },
)
FormField.displayName = 'FormField'

export {
  FormItem,
  FormLabel,
  FormControl,
  FormMessage,
  FormDescription,
  FieldGroup,
  FieldSet,
  FieldLegend,
}
