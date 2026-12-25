'use client'

import * as React from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { AlertTriangle, X } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { Button } from './button'
import { Kbd, KbdGroup } from './kbd'
import { Field, FieldLabel, Input } from './input'
import { Text } from './text'

const Dialog = DialogPrimitive.Root
const DialogTrigger = DialogPrimitive.Trigger
const DialogPortal = DialogPrimitive.Portal
const DialogClose = DialogPrimitive.Close

const DialogOverlay = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    data-slot="dialog-overlay"
    className={cn(
      'fixed inset-0 z-50 bg-black/60 data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 motion-reduce:animate-none',
      className
    )}
    {...props}
  />
))
DialogOverlay.displayName = DialogPrimitive.Overlay.displayName

const DIALOG_SIZE_CLASSES: Record<string, string> = {
  sm: 'max-w-sm',
  md: 'max-w-lg',
  lg: 'max-w-2xl',
  xl: 'max-w-4xl',
  /** Data viewers (full tables, wide charts). */
  '2xl': 'max-w-[min(94vw,80rem)]',
}

export interface DialogContentProps
  extends React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content> {
  size?: 'sm' | 'md' | 'lg' | 'xl' | '2xl' | string
  overlayClassName?: string
  /** Render the built-in round X in the top-right corner (default). Turn off when the dialog draws its own close control. */
  showCloseButton?: boolean
}

const DialogContent = React.forwardRef<HTMLDivElement, DialogContentProps>(
  (
    {
      className,
      children,
      size = 'md',
      overlayClassName,
      showCloseButton = true,
      ...props
    },
    ref
  ) => {
    const sizeClass = DIALOG_SIZE_CLASSES[size] ?? 'max-w-lg'

    return (
      <DialogPortal>
        <DialogOverlay className={overlayClassName} />
        <DialogPrimitive.Content
          ref={ref}
          aria-modal="true"
          className={cn(
            // Fade and scale in place: the centring uses `translate`, so a slide here adds to it and the dialog flies in from a corner.
            // DESIGN.md: 16px corners (rounded-2xl), single hairline border, no drop shadow.
            'fixed left-[50%] top-[50%] z-50 flex max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] translate-x-[-50%] translate-y-[-50%] flex-col gap-0 overflow-hidden overscroll-contain rounded-2xl border border-(--border-default) bg-(--surface-bg) p-0 shadow-none duration-150 ease-out data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-[0.97] data-[state=open]:zoom-in-[0.97] motion-reduce:animate-none',
            sizeClass,
            className
          )}
          {...props}
        >
          {children}
          {showCloseButton && (
          <DialogPrimitive.Close
            aria-label="Close"
            className="absolute right-3.5 top-3.5 inline-flex size-7 items-center justify-center rounded-full text-(--text-muted) transition-colors hover:bg-(--surface-subtle) hover:text-(--text-default) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50"
          >
            <X className="size-4" aria-hidden="true" />
            <Text as="span" className="sr-only">Close</Text>
          </DialogPrimitive.Close>
          )}
        </DialogPrimitive.Content>
      </DialogPortal>
    )
  }
)
DialogContent.displayName = 'DialogContent'

export interface DialogHeaderProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Optional leading icon rendered in the standard dialog header badge. */
  icon?: React.ReactNode
  /** Visual tone for the leading icon badge. Defaults to 'accent'. */
  iconTone?: 'accent' | 'danger' | 'neutral'
  /** Optional strip rendered below the title row inside the header band (e.g. live summary). */
  below?: React.ReactNode
}

const DIALOG_HEADER_ICON_TONE: Record<NonNullable<DialogHeaderProps['iconTone']>, string> = {
  accent: 'border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)',
  danger: 'border-(--danger-border) bg-(--danger-surface) text-(--danger-foreground)',
  neutral: 'border-(--border-subtle) bg-(--surface-subtle) text-(--text-soft)',
}

const DialogHeader = ({
  className,
  icon,
  iconTone = 'accent',
  below,
  children,
  ...props
}: DialogHeaderProps) => (
  <div
    data-slot="dialog-header"
    className={cn(
      'flex shrink-0 flex-col gap-3 border-b border-(--border-subtle) px-5 py-4 text-left',
      !below && 'pr-12',
      className,
    )}
    {...props}
  >
    <div className={cn('flex items-start gap-3', below && 'pr-8')}>
      {icon ? (
        <span
          aria-hidden="true"
          className={cn(
            'mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md border [&_svg]:size-4',
            DIALOG_HEADER_ICON_TONE[iconTone],
          )}
        >
          {icon}
        </span>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">{children}</div>
    </div>
    {below}
  </div>
)
DialogHeader.displayName = 'DialogHeader'

const DialogFooter = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div
    data-slot="dialog-footer"
    className={cn(
      'flex shrink-0 flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3',
      className,
    )}
    {...props}
  />
)
DialogFooter.displayName = 'DialogFooter'

const DialogTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title
    ref={ref}
    className={cn('text-base font-semibold leading-tight tracking-tight text-(--text-default)', className)}
    {...props}
  />
))
DialogTitle.displayName = DialogPrimitive.Title.displayName

const DialogDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Description ref={ref} className={cn('text-xs leading-normal text-(--text-muted)', className)} {...props} />
))
DialogDescription.displayName = DialogPrimitive.Description.displayName

const DialogBody = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div
    data-slot="dialog-body"
    className={cn(
      'min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4',
      className
    )}
    {...props}
  />
)
DialogBody.displayName = 'DialogBody'

export interface ConfirmDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  itemName?: React.ReactNode
  itemKind?: string
  description?: React.ReactNode
  consequence?: React.ReactNode
  confirmLabel?: string
  cancelLabel?: string
  confirmLoading?: boolean
  /** Keeps the confirm button off while the consequence is still being worked out. */
  confirmDisabled?: boolean
  onConfirm: () => void
  confirmWord?: string
  variant?: 'destructive' | 'default'
  className?: string
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  itemName,
  itemKind = 'Item',
  description,
  consequence,
  confirmLabel,
  cancelLabel = 'Cancel',
  confirmLoading = false,
  confirmDisabled = false,
  onConfirm,
  confirmWord,
  variant = 'destructive',
  className,
}: ConfirmDialogProps) {
  const [typedWord, setTypedWord] = React.useState('')
  const [prevOpen, setPrevOpen] = React.useState(open)
  if (prevOpen !== open) {
    setPrevOpen(open)
    if (!open) setTypedWord('')
  }
  const isDestructive = variant === 'destructive'
  const resolvedConfirmLabel = confirmLabel ?? (isDestructive ? 'Delete' : 'Confirm')
  const isConfirmDisabled = confirmLoading || confirmDisabled || (confirmWord ? typedWord.trim() !== confirmWord : false)

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      if (!isConfirmDisabled) {
        e.preventDefault()
        onConfirm()
      }
    }
  }

  const confirmInputId = React.useId()

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* 448px: wide enough that a one-line description stays on two lines, narrow enough to read as a prompt. */}
      <DialogContent
        size="sm"
        className={cn('max-w-md', className)}
        onKeyDown={handleKeyDown}
      >
        <DialogHeader
          icon={isDestructive ? <AlertTriangle /> : undefined}
          iconTone="danger"
        >
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {description ?? 'Review the item below before confirming this action.'}
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="flex flex-col gap-3.5">
          {itemName && (
            // Outlined, on the dialog surface: the item is named, not a second panel.
            <div className="flex flex-col gap-0.5 rounded-md border border-(--border-subtle) bg-(--surface-subtle)/50 px-3 py-2.5">
              <Text as="span" tone="muted" className="text-eyebrow-sm leading-normal">{itemKind}</Text>
              <Text as="span" size="xs" weight="semibold" leading="normal" truncate>{itemName}</Text>
            </div>
          )}

          {(consequence || isDestructive) && (
            <Text tone="soft" size="xs" leading="relaxed">
              {consequence}
              {consequence && isDestructive && ' '}
              {isDestructive && (
                <Text as="span" weight="medium" tone="danger">This action cannot be undone.</Text>
              )}
            </Text>
          )}

          {confirmWord && (
            <Field className="gap-1.5">
              <FieldLabel htmlFor={confirmInputId} className="text-xs font-normal text-(--text-soft)">
                Type <Text as="span" weight="semibold" className="font-mono">{confirmWord}</Text> to confirm
              </FieldLabel>
              <Input
                id={confirmInputId}
                inputSize="sm"
                value={typedWord}
                onChange={(e) => setTypedWord(e.target.value)}
                placeholder={confirmWord}
                autoComplete="off"
              />
            </Field>
          )}
        </DialogBody>

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label={cancelLabel}
            disabled={confirmLoading}
            onClick={() => onOpenChange(false)}
            className="pl-3 pr-[5px]"
          >
            <Text as="span" size="xs">{cancelLabel}</Text>
            <Kbd className="rounded-[3px]">Esc</Kbd>
          </Button>
          <Button
            type="button"
            variant={isDestructive ? 'destructive' : 'default'}
            size="sm"
            aria-label={resolvedConfirmLabel}
            disabled={isConfirmDisabled}
            onClick={onConfirm}
            className="pl-3 pr-[5px]"
          >
            <Text as="span" size="xs">{confirmLoading ? 'Processing…' : resolvedConfirmLabel}</Text>
            <KbdGroup className="[&_[data-slot=kbd]]:rounded-[3px]">⌘ Enter</KbdGroup>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export {
  Dialog,
  DialogTrigger,
  DialogPortal,
  DialogClose,
  DialogOverlay,
  DialogContent,
  DialogHeader,
  DialogFooter,
  DialogTitle,
  DialogDescription,
  DialogBody,
}
