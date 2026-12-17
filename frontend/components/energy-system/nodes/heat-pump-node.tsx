'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Thermometer } from '@/components/ui/solar-icons'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

const HANDLE_BASE = {
  width: 10,
  height: 10,
  border: '2px solid var(--surface-bg)',
  borderRadius: '50%',
  opacity: 0,
} as const

export const HeatPumpNode = memo(function HeatPumpNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--node-heat-pump)"
        glowColor="color-mix(in srgb, var(--node-heat-pump) 22%, transparent)"
        iconBg="var(--node-heat-pump)"
        icon={<Thermometer className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label="Heat pump"
        spec={`COP ${d.efficiency.toFixed(1)} · ${d.capacity_kw} kW`}
        specColor="text-(--danger-foreground)"
        resultOverlay={d.resultOverlay}
      />

      <Handle
        type="target" position={Position.Bottom} id="elec-in"
        style={{ ...HANDLE_BASE, background: 'var(--node-elec-demand)', bottom: -5, left: '50%' }}
      />
      <Handle
        type="source" position={Position.Right} id="heat-out"
        style={{ ...HANDLE_BASE, background: 'var(--node-heat-demand)', right: -5 }}
      />
    </div>
  )
})
