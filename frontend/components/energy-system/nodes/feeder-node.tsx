'use client'

import { memo } from 'react'
import { GitBranch } from '@/components/ui/solar-icons'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

export const FeederNode = memo(function FeederNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--success-solid)"
        glowColor="color-mix(in srgb, var(--success-solid) 20%, transparent)"
        iconBg="var(--success-solid)"
        icon={<GitBranch className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label={d.label}
        spec="LV feeder"
        specColor="text-(--success-foreground)"
      />

      <Handle
        type="target"
        position={Position.Left}
        id="left"
        style={{ width: 10, height: 10, background: 'var(--success-solid)', border: '2px solid var(--surface-bg)', borderRadius: '50%', left: -5, top: '50%', transform: 'translateY(-50%)', opacity: 0 }}
      />
      <Handle
        type="source"
        position={Position.Right}
        id="right"
        style={{ width: 10, height: 10, background: 'var(--success-solid)', border: '2px solid var(--surface-bg)', borderRadius: '50%', right: -5, top: '50%', transform: 'translateY(-50%)', opacity: 0 }}
      />
    </div>
  )
})
