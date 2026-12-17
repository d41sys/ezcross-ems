'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Zap } from '@/components/ui/solar-icons'
import { Text } from '@/components/ui'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

export const ElectricityDemandNode = memo(function ElectricityDemandNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--node-elec-demand)"
        glowColor="color-mix(in srgb, var(--node-elec-demand) 22%, transparent)"
        iconBg="var(--node-elec-demand)"
        icon={<Zap className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label={d.label}
        spec="Electricity demand"
        specColor="text-(--success-foreground)"
        showSpec={false}
        resultOverlay={d.resultOverlay}
      >
        <div className="flex h-7 items-center justify-between gap-3 rounded-[6px] bg-(--surface-subtle) px-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <div className="h-2 w-2 shrink-0 rounded-full bg-(--node-elec-demand)" />
            <Text size="xs" tone="muted" truncate>Demand</Text>
          </div>
          <Text size="xs" weight="semibold" mono tone="success" className="shrink-0 whitespace-nowrap">
            {d.live_data_available
              ? `${Number(d.live_building_demand_kw ?? 0).toFixed(1)} kW`
              : `${d.power_contract_kw ?? 0} kW`}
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
