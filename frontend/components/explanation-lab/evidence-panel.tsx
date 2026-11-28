'use client'

import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { Button, Collapse, Text } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { cn } from '@/lib/utils'
import type { ExplanationArtifact, ExplanationBlock, ExplanationSelection } from '@/types/explanation-artifact'
import { EvidenceAgentThread } from './evidence-agent-thread'

interface EvidencePanelProps {
  selection: ExplanationSelection
  artifact: ExplanationArtifact
  blocks: ExplanationBlock[]
}

/**
 * Body of the evidence drawer: the grounded assistant first, the provenance of every computed block
 * one click away underneath.
 */
export function EvidencePanel({ selection, artifact, blocks }: EvidencePanelProps) {
  const [open, setOpen] = useState(false)
  return (
    <div className="flex flex-col gap-4" aria-label="Evidence panel">
      <EvidenceAgentThread selection={selection} artifact={artifact} blocks={blocks} />

      <section className="border-t border-(--border-subtle) pt-3">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setOpen(o => !o)}
          aria-expanded={open}
          className="flex h-auto w-full items-center justify-between gap-2 px-2 py-2 text-left"
        >
          <Text variant="eyebrow" tone="muted">Evidence provenance</Text>
          <ChevronDown className={cn('size-4 shrink-0 text-(--text-soft) transition-transform', open && 'rotate-180')} aria-hidden="true" />
        </Button>
        <Collapse open={open} lazy innerClassName="px-2 pt-2">
          {blocks.length === 0 ? (
            <Text size="xs" tone="muted">No evidence blocks computed yet — press Recompute.</Text>
          ) : (
            <div className="flex flex-col gap-2">
              <Text size="xs" tone="muted">Artifact v{artifact.version} · {artifact.provider}</Text>
              <dl className="relative isolate -mx-2 flex flex-col gap-1">
                <SlidingHighlight items="[data-slot=evidence-row]" className="rounded-sm bg-(--surface-hover)" />
                {blocks.map(b => {
                  const rows = (b.provenance as { validationRows?: number } | null)?.validationRows
                  return (
                    <div key={b.id} data-slot="evidence-row" className="flex flex-col gap-0.5 rounded-xs px-2 py-1">
                      <Text as="dt" mono size="xs" tone="default" truncate>{b.block_id}</Text>
                      <Text as="dd" size="xs" tone="soft">
                        {b.method}
                        {b.units ? ` · ${b.units}` : ''}
                        {rows != null ? ` · ${rows} rows` : ''}
                      </Text>
                    </div>
                  )
                })}
              </dl>
            </div>
          )}
        </Collapse>
      </section>
    </div>
  )
}
