'use client'

import * as React from 'react'
import {
  CircleCheck,
  Info,
  LoaderCircle,
  OctagonX,
  TriangleAlert,
} from '@/components/ui/solar-icons'
import { useTheme } from 'next-themes'
import { Toaster as Sonner, toast as sonnerToast } from 'sonner'

type ToasterProps = React.ComponentProps<typeof Sonner>

const Toaster = ({ ...props }: ToasterProps) => {
  // `theme` is the stored preference ("system" by default); the rendered theme
  // is `forcedTheme` (Storybook) or `resolvedTheme` (app).
  const { forcedTheme, resolvedTheme } = useTheme()
  const theme = (forcedTheme ?? resolvedTheme ?? 'light') as ToasterProps['theme']

  return (
    <Sonner
      theme={theme}
      className="toaster group"
      icons={{
        success: <CircleCheck className="size-4 text-(--success-solid)" />,
        info: <Info className="size-4 text-(--info-solid)" />,
        warning: <TriangleAlert className="size-4 text-(--warning-solid)" />,
        error: <OctagonX className="size-4 text-(--danger-solid)" />,
        loading: <LoaderCircle className="size-4 animate-spin text-(--text-muted)" />,
      }}
      toastOptions={{
        classNames: {
          // sonner injects unlayered CSS that beats Tailwind's layered
          // utilities, so the DS surface is applied with `!`.
          toast:
            'group toast !rounded-md !border !border-(--border-default) !bg-(--surface-bg) !text-(--text-default) !shadow-none data-[type=success]:!border-[color-mix(in_oklab,var(--success-foreground)_45%,var(--border-default))] data-[type=error]:!border-[color-mix(in_oklab,var(--danger-foreground)_45%,var(--border-default))] data-[type=warning]:!border-[color-mix(in_oklab,var(--warning-foreground)_45%,var(--border-default))] data-[type=info]:!border-[color-mix(in_oklab,var(--info-foreground)_45%,var(--border-default))]',
          title: '!text-sm !font-medium',
          description: '!text-(--text-soft)',
          actionButton:
            '!bg-(--interactive-primary-bg) !text-(--interactive-primary-text) !rounded-sm !text-xs !font-medium',
          cancelButton:
            '!bg-(--surface-subtle) !text-(--text-default) !rounded-sm !text-xs !font-medium',
        },
      }}
      {...props}
    />
  )
}

export type ToastType = 'success' | 'error' | 'warning' | 'info'

export interface ToastOptions {
  description?: string
  action?: {
    label: string
    onClick: () => void
  }
  cancel?: {
    label: string
    onClick: () => void
  }
}

function showToast(type: ToastType, message: string, options?: ToastOptions) {
  const id = options
    ? sonnerToast[type](message, options)
    : sonnerToast[type](message)
  return { id }
}

const toastApi = { toast: showToast }

/**
 * Stable module object hook kept for call semantics and tests.
 */
export function useToast() {
  return toastApi
}

export { Toaster, sonnerToast as toast }
