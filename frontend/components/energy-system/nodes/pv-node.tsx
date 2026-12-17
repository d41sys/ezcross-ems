'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Sun } from '@/components/ui/solar-icons'
import { Text } from '@/components/ui'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

export const PvNode = memo(function PvNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--node-pv)"
        glowColor="color-mix(in srgb, var(--node-pv) 28%, transparent)"
        iconBg="var(--node-pv)"
        icon={<Sun className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label="Photovoltaic"
        spec={`${d.capacity_kw} kWp`}
        specColor="text-(--warning-foreground)"
        showSpec={false}
        resultOverlay={d.resultOverlay}
      >
        <div className="flex h-7 items-center justify-between gap-2 rounded-[6px] bg-(--warning-surface) px-2">
          <Text size="xs" weight="medium" tone="warning" truncate>PV generation</Text>
          <Text size="xs" weight="medium" mono tone="warning" className="shrink-0 whitespace-nowrap">
            {d.live_data_available
              ? `${Number(d.live_pv_generation_kw ?? 0).toFixed(1)} kW`
              : `${d.capacity_kw} kWp`}
          </Text>
        </div>
      </NodeShell>
      <Handle
        type="source" position={Position.Bottom} id="elec-out"
        style={{ width: 10, height: 10, background: 'var(--node-elec-demand)', border: '2px solid var(--surface-bg)', borderRadius: '50%', bottom: -5, opacity: 0 }}
      />
    </div>
  )
})
