'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Flame } from '@/components/ui/solar-icons'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

export const BoilerNode = memo(function BoilerNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--node-boiler)"
        glowColor="color-mix(in srgb, var(--node-boiler) 25%, transparent)"
        iconBg="var(--node-boiler)"
        icon={<Flame className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label="Gas boiler"
        spec={`${d.capacity_kw} kW · η ${d.efficiency}%`}
        specColor="text-(--warning-foreground)"
        resultOverlay={d.resultOverlay}
      />

      <Handle
        type="source" position={Position.Right} id="heat-out"
        style={{ width: 10, height: 10, background: 'var(--node-heat-demand)', border: '2px solid var(--surface-bg)', borderRadius: '50%', right: -5, opacity: 0 }}
      />
    </div>
  )
})
