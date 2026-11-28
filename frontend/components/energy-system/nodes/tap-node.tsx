'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'

export const TAP_NODE_W = 16
const TAP_NODE_H = 16

export const TapNode = memo(function TapNode({ selected }: NodeProps) {
  const color = selected ? 'var(--interactive-primary-bg)' : 'var(--node-grid)'
  return (
    <div
      style={{
        width: TAP_NODE_W,
        height: TAP_NODE_H,
        borderRadius: '50%',
        background: 'var(--surface-bg)',
        border: `3px solid ${color}`,
        transition: 'border-color 120ms ease',
        userSelect: 'none',
      }}
    >
      <Handle
        type="target"
        position={Position.Top}
        id="top"
        style={{ width: 6, height: 6, background: 'transparent', border: 'none', top: 0, left: '50%', transform: 'translateX(-50%)', opacity: 0 }}
      />
      <Handle
        type="source"
        position={Position.Bottom}
        id="bottom"
        style={{ width: 6, height: 6, background: 'transparent', border: 'none', bottom: 0, top: 'auto', left: '50%', transform: 'translateX(-50%)', opacity: 0 }}
      />
    </div>
  )
})
