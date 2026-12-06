'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Network } from 'lucide-react'
import { Text } from '@/components/ui'
import type { NodeResultOverlay } from '../diagram-results-overlay'
import { NodeShell } from './node-shell'

interface LecNodeData {
  label: string
  lecId: number
  buildingCount?: number
  resultOverlay?: NodeResultOverlay
}

export const LecNode = memo(function LecNode({ data, selected }: NodeProps) {
  const d = data as unknown as LecNodeData
  const buildingCount = d.buildingCount ?? 0
  const buildingLabel = buildingCount === 1 ? 'building' : 'buildings'

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled
        accentColor="var(--node-elec-demand)"
        glowColor="color-mix(in srgb, var(--node-elec-demand) 22%, transparent)"
        iconBg="var(--node-elec-demand)"
        icon={<Network className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label={d.label}
        spec="Energy community"
        specColor="text-(--success-foreground)"
        showSpec={false}
        resultOverlay={d.resultOverlay}
      >
        <div className="flex h-7 items-center justify-between gap-3 rounded-[6px] bg-(--surface-subtle) px-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <div className="h-2 w-2 shrink-0 rounded-full bg-(--node-elec-demand)" />
            <Text size="xs" tone="muted" truncate>Members</Text>
          </div>
          <Text size="xs" weight="semibold" mono tone="success" className="shrink-0 whitespace-nowrap">
            {buildingCount} {buildingLabel}
          </Text>
        </div>
      </NodeShell>
      <Handle
        type="target"
        position={Position.Left}
        id="elec-in"
        style={{ width: 10, height: 10, background: 'var(--node-elec-demand)', border: '2px solid var(--surface-bg)', borderRadius: '50%', left: -5, top: '50%', transform: 'translateY(-50%)', opacity: 0 }}
      />
    </div>
  )
})
