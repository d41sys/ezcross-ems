'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Flame } from '@/components/ui/solar-icons'
import { Text } from '@/components/ui'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

export const HeatDemandNode = memo(function HeatDemandNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--node-heat-demand)"
        glowColor="color-mix(in srgb, var(--node-heat-demand) 22%, transparent)"
        iconBg="var(--node-heat-demand)"
        icon={<Flame className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label={d.label}
        spec="Heat demand"
        specColor="text-(--danger-foreground)"
        showSpec={false}
        resultOverlay={d.resultOverlay}
      >
        <div className="flex h-7 items-center justify-between gap-3 rounded-[6px] bg-(--surface-subtle) px-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <div className="h-2 w-2 shrink-0 rounded-full bg-(--node-heat-demand)" />
            <Text size="xs" tone="muted" truncate>Demand</Text>
          </div>
          <Text size="xs" weight="semibold" mono tone="danger" className="shrink-0 whitespace-nowrap">{d.heat_demand_kw} kW</Text>
        </div>
      </NodeShell>
      <Handle
        type="target"
        position={Position.Left}
        id="heat-in"
        style={{ width: 10, height: 10, background: 'var(--node-heat-demand)', border: '2px solid var(--surface-bg)', borderRadius: '50%', left: -5, top: '50%', transform: 'translateY(-50%)', opacity: 0 }}
      />
    </div>
  )
})
