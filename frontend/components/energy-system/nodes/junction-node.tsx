'use client'

import { Handle, Position, type NodeProps } from '@xyflow/react'

interface JunctionData {
  carrier?: 'electricity' | 'heat'
}

export function JunctionNode({ data }: NodeProps) {
  const carrier = (data as JunctionData | undefined)?.carrier ?? 'electricity'
  const color = carrier === 'heat' ? 'var(--node-heat-demand)' : 'var(--node-elec-demand)'

  return (
    <div
      className="pointer-events-none h-4 w-4 rounded-full border-[3px] bg-(--surface-bg)"
      style={{ borderColor: color }}
      aria-hidden="true"
    >
      <Handle
        id="left"
        type="target"
        position={Position.Left}
        style={{ width: 8, height: 8, background: color, top: '50%', opacity: 0 }}
      />
      <Handle
        id="right"
        type="source"
        position={Position.Right}
        style={{ width: 2, height: 2, background: color, top: '50%'}}
      />
      <Handle
        id="top-in"
        type="target"
        position={Position.Top}
        style={{ width: 8, height: 8, background: color, border: '2px solid var(--surface-bg)', left: '50%', opacity: 0 }}
      />
      <Handle
        id="top-out"
        type="source"
        position={Position.Top}
        style={{ width: 8, height: 8, background: color, border: '2px solid var(--surface-bg)', left: '50%', opacity: 0 }}
      />
      <Handle
        id="bottom-out"
        type="source"
        position={Position.Bottom}
        style={{ width: 8, height: 8, background: color, border: '2px solid var(--surface-bg)', left: '50%', opacity: 0 }}
      />
      <Handle
        id="bottom-in"
        type="target"
        position={Position.Bottom}
        style={{ width: 8, height: 8, background: color, border: '2px solid var(--surface-bg)', left: '50%', opacity: 0 }}
      />
    </div>
  )
}
