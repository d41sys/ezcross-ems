import type { ReactNode } from 'react'
import { ChevronRight } from '@/components/ui/solar-icons'
import { Text } from '@/components/ui'
import { cn } from '@/lib/utils'

/** Shared timing for agent disclosure motion; reduced motion disables it. */
export const AGENT_MOTION = 'duration-200 ease-(--ease-out-soft) motion-reduce:transition-none'

export function AgentChevron({ open, className }: { open: boolean; className?: string }) {
  return (
    <ChevronRight
      aria-hidden="true"
      className={cn('size-3.5 shrink-0 text-(--text-muted) transition-transform', AGENT_MOTION, open && 'rotate-90', className)}
    />
  )
}

export type AgentStatusTone = 'done' | 'active' | 'pending' | 'warning' | 'failed' | 'idle'

const GLYPH_TONE: Record<AgentStatusTone, string> = {
  done: 'border-(--success-solid) bg-(--success-solid)',
  active: 'border-(--accent-text)',
  pending: 'border-dashed border-(--text-muted)',
  warning: 'border-(--warning-solid) bg-(--warning-solid)',
  failed: 'border-(--danger-solid) bg-(--danger-solid)',
  idle: 'border-(--text-muted)',
}

/** 10px status mark: filled = settled, ring = in progress (pulsing), dashed = waiting. */
export function AgentStatusGlyph({ tone, className }: { tone: AgentStatusTone; className?: string }) {
  return (
    <span aria-hidden="true" className={cn('relative flex size-2.5 shrink-0', className)}>
      {tone === 'active' && (
        <span className="absolute inset-0 rounded-full bg-(--accent-text) opacity-40 motion-safe:animate-ping" />
      )}
      <span className={cn('relative size-2.5 rounded-full border-[1.5px] transition-[background-color,border-color]', AGENT_MOTION, GLYPH_TONE[tone])} />
    </span>
  )
}

export interface AgentBlockProps {
  /** Mono eyebrow title, e.g. "Inputs", "Experiment plan". */
  title: ReactNode
  icon?: ReactNode
  /** Right side of the header: counts, version, hash (render numbers with text-numeric). */
  meta?: ReactNode
  /** Replaces the default header row (used by collapsible blocks). */
  header?: ReactNode
  footer?: ReactNode
  children?: ReactNode
  className?: string
  'aria-label'?: string
}

export function AgentBlock({ title, icon, meta, header, footer, children, className, ...rest }: AgentBlockProps) {
  return (
    <section
      data-slot="agent-block"
      aria-label={rest['aria-label']}
      className={cn('overflow-hidden rounded-lg border border-(--border-default) bg-(--surface-bg)', className)}
    >
      {header ?? (
        <header className="flex h-10 items-center gap-2 border-b border-(--border-subtle) px-3">
          {icon && <span className="flex text-(--text-muted) [&_svg]:size-3.5" aria-hidden="true">{icon}</span>}
          <Text as="h3" variant="eyebrow" className="whitespace-nowrap">
            {title}
          </Text>
          {meta && <div className="ml-auto flex min-w-0 items-center gap-2">{meta}</div>}
        </header>
      )}
      {children}
      {footer && (
        <footer className="flex items-center gap-2 border-t border-(--border-subtle) px-3 py-2">
          {footer}
        </footer>
      )}
    </section>
  )
}
