// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/parts.tsx (MIT, © Mario Zechner / Stencil Labs)
import type { ReactNode } from 'react'
import { Text } from '@/components/ui'

/** Marker for arguments or details that arrived with the wrong JSON shape (omp `InvalidArg`). */
export function InvalidArg({ what = 'arguments', inline = false }: { what?: string; inline?: boolean }) {
  return (
    <Text as="span" size="xs" mono tone="danger" data-slot="tool-invalid" className={inline ? undefined : 'block'}>
      [invalid {what}]
    </Text>
  )
}

/** Muted mono summary text for the tool row. */
export function SummaryText({ children }: { children: ReactNode }) {
  if (!children) return null
  return (
    <Text as="span" size="xs" mono tone="muted" truncate className="min-w-0 text-left">
      {children}
    </Text>
  )
}

/** One-line argument digest: `service=optimisation, algorithm_ids=[1]`. */
export function summariseArgs(args: Record<string, unknown>): string {
  return Object.entries(args)
    .map(([key, value]) => {
      const shown =
        value === null || typeof value !== 'object' ? String(value) : Array.isArray(value) ? `[${value.length}]` : '{…}'
      return `${key}=${shown}`
    })
    .join(', ')
}
