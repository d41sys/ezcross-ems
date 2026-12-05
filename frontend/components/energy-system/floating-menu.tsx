'use client'

import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
  DropdownMenuLabel,
  Text,
} from '@/components/ui'

interface FloatingMenuProps {
  /** Viewport coordinates the menu should anchor to (React Flow right-click). */
  x: number
  y: number
  /** Eyebrow label shown at the top of the menu. */
  title: string
  /** Optional right-aligned meta content next to the title (e.g. distance). */
  titleMeta?: ReactNode
  onClose: () => void
  children: ReactNode
  ariaLabel?: string
  minWidthClass?: string
}

/**
 * Positional menu built on the DS DropdownMenu (Radix). A zero-size virtual
 * trigger is placed at {x,y}; Radix then owns focus trapping, arrow-key
 * navigation, Escape/click-outside dismissal, and collision-aware flipping —
 * replacing the chrome each editor menu previously hand-rolled.
 */
export function FloatingMenu({
  x,
  y,
  title,
  titleMeta,
  onClose,
  children,
  ariaLabel,
  minWidthClass = 'min-w-[200px]',
}: FloatingMenuProps) {
  const triggerRef = useRef<HTMLSpanElement>(null)

  // Keep the invisible trigger positioned under the cursor so the menu anchors there.
  const style = useMemo<React.CSSProperties>(
    () => ({ position: 'fixed', left: x, top: y, width: 0, height: 0 }),
    [x, y],
  )

  // Radix opens on trigger interaction; open programmatically on mount instead.
  useEffect(() => {
    triggerRef.current?.click()
  }, [])

  return (
    <DropdownMenu defaultOpen onOpenChange={(open) => !open && onClose()}>
      <DropdownMenuTrigger asChild>
        <span ref={triggerRef} style={style} aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        side="bottom"
        sideOffset={2}
        className={cn(minWidthClass, 'shadow-none')}
        aria-label={ariaLabel ?? `${title} actions`}
        onCloseAutoFocus={(event) => event.preventDefault()}
      >
        <DropdownMenuLabel className="flex items-center justify-between gap-3">
          <Text as="span" variant="eyebrow" truncate>{title}</Text>
          {titleMeta}
        </DropdownMenuLabel>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
