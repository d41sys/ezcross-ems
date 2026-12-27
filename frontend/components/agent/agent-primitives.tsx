import { useState, type ReactNode } from 'react'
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

const MARK: Record<Exclude<AgentStatusTone, 'active' | 'pending'>, { disc: string; ink: string; path: string }> = {
  done: { disc: 'fill-(--success-surface)', ink: 'text-(--success-foreground)', path: 'M4.9 8.3l2.1 2.1 4.1-4.5' },
  warning: { disc: 'fill-(--warning-surface)', ink: 'text-(--warning-foreground)', path: 'M8 4.6v4M8 11.2v.1' },
  failed: { disc: 'fill-(--danger-surface)', ink: 'text-(--danger-foreground)', path: 'M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4' },
  idle: { disc: 'fill-(--surface-subtle)', ink: 'text-(--text-muted)', path: 'M5.4 8h5.2' },
}

/**
 * 16px status mark: a tick, cross, bar or exclamation on a tinted disc once settled, a turning ring
 * while it runs, a dashed ring while it waits. The mark draws itself when the state changes in view.
 */
export function AgentStatusGlyph({ tone, className }: { tone: AgentStatusTone; className?: string }) {
  const [first] = useState(tone)
  const changed = tone !== first
  return (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      data-tone={tone}
      className={cn('size-4 shrink-0', className)}
    >
      {tone === 'active' ? (
        <g className="origin-center text-(--accent-text) motion-safe:animate-spin">
          <circle cx="8" cy="8" r="6.25" stroke="var(--border-strong)" />
          <circle cx="8" cy="8" r="6.25" pathLength="100" strokeDasharray="28 100" stroke="currentColor" />
        </g>
      ) : tone === 'pending' ? (
        <circle cx="8" cy="8" r="6.25" strokeDasharray="2.4 2.5" stroke="var(--text-muted)" />
      ) : (
        <g key={tone} className={cn('origin-center', MARK[tone].ink, changed && 'agent-pop')}>
          <circle cx="8" cy="8" r="8" className={MARK[tone].disc} />
          <path d={MARK[tone].path} pathLength="1" stroke="currentColor" className={changed ? 'agent-draw' : undefined} />
        </g>
      )}
    </svg>
  )
}

export interface AgentBlockProps {
  /** What the card is about, e.g. "Inputs", "Experiment plan". */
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

/**
 * Card in the thread: a tinted tray that holds the title and the actions, with the content on a white
 * sheet inset 4px in it (12px corners outside, 8px inside, so the curves run parallel).
 */
export function AgentBlock({ title, icon, meta, header, footer, children, className, ...rest }: AgentBlockProps) {
  return (
    <section
      data-slot="agent-block"
      aria-label={rest['aria-label']}
      className={cn('flex flex-col rounded-lg bg-(--surface-subtle) p-1', className)}
    >
      {header ?? (
        <header className="flex h-8 shrink-0 items-center gap-2 px-2">
          {icon && <span className="flex text-(--text-muted) [&_svg]:size-3.5" aria-hidden="true">{icon}</span>}
          <Text as="h3" variant="body" weight="medium" className="whitespace-nowrap">
            {title}
          </Text>
          {meta && <div className="ml-auto flex min-w-0 items-center gap-2">{meta}</div>}
        </header>
      )}
      <div className="overflow-hidden rounded-md bg-(--surface-bg)">{children}</div>
      {footer && <footer className="flex items-center gap-2 pt-1">{footer}</footer>}
    </section>
  )
}
