'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import type { EnergyNodeData } from '../types'
import { NodeResultBadge } from './node-result-badge'

const R = 23
const CX = R + 1          // 1 px stroke margin so stroke isn't clipped
const CY1 = R + 1
const CY2 = CY1 + R * 2 - 5   // 5 px overlap between circles
export const TRANSFORMER_NODE_WIDTH = CX * 2
const SVG_W = TRANSFORMER_NODE_WIDTH      // circles fill the full SVG width
const SVG_H = CY2 + R + 1

export const TransformerNode = memo(function TransformerNode({ data, selected }: NodeProps) {
  const d = (data as unknown as Partial<EnergyNodeData>) ?? {}
  const stroke = selected ? 'var(--interactive-primary-bg)' : 'var(--node-grid)'
  const sw = selected ? 2.5 : 2

  return (
    <div style={{ position: 'relative', width: SVG_W, userSelect: 'none' }}>
      <svg
        width={SVG_W}
        height={SVG_H}
        viewBox={`0 0 ${SVG_W} ${SVG_H}`}
        style={{ display: 'block', overflow: 'visible' }}
        aria-label="Transformer"
      >
        {/* Primary winding */}
        <circle cx={CX} cy={CY1} r={R} fill="var(--surface-bg)" stroke={stroke} strokeWidth={sw} />
        {/* Secondary winding */}
        <circle cx={CX} cy={CY2} r={R} fill="var(--surface-bg)" stroke={stroke} strokeWidth={sw} />
      </svg>

      {/* Handles pinned to the actual circle edges */}
      <Handle
        type="target"
        position={Position.Top}
        id="top"
        style={{ opacity: 0, left: '50%', transform: 'translateX(-50%)', top: 0, bottom: 'auto' }}
      />
      <Handle
        type="source"
        position={Position.Bottom}
        id="bottom"
        style={{ opacity: 0, left: '50%', transform: 'translateX(-50%)', top: SVG_H, bottom: 'auto' }}
      />
      {d.resultOverlay && (
        <div className="pointer-events-none absolute left-1/2 top-full -translate-x-1/2">
          <NodeResultBadge overlay={d.resultOverlay} compact />
        </div>
      )}
    </div>
  )
})
