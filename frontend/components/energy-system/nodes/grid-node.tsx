'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import type { EnergyNodeData } from '../types'
import { NodeResultBadge } from './node-result-badge'

export const GRID_NODE_SIZE = 63

const W = GRID_NODE_SIZE
const H = GRID_NODE_SIZE
const HATCH_STEP = 5.25

export const GridNode = memo(function GridNode({ data, selected }: NodeProps) {
  const d = (data as unknown as Partial<EnergyNodeData>) ?? {}
  const stroke = selected ? 'var(--interactive-primary-bg)' : 'var(--text-soft)'
  const sw = selected ? 2.5 : 2

  // Build diagonal hatch lines clipped to the box interior
  const hatchLines: React.ReactElement[] = []
  for (let d = HATCH_STEP; d < W + H; d += HATCH_STEP) {
    const x1 = Math.max(0, d - H)
    const y1 = Math.min(H, d)
    const x2 = Math.min(W, d)
    const y2 = Math.max(0, d - W)
    hatchLines.push(
      <line
        key={d}
        x1={x1} y1={y1}
        x2={x2} y2={y2}
        stroke="var(--border-strong)"
        strokeWidth={1}
      />,
    )
  }

  return (
    <div style={{ position: 'relative', width: W, userSelect: 'none' }}>
      <svg
        width={W}
        height={H}
        viewBox={`0 0 ${W} ${H}`}
        style={{ display: 'block', overflow: 'visible' }}
        aria-label="MV grid source"
      >
        <defs>
          <clipPath id="grid-box-clip">
            <rect x={1} y={1} width={W - 2} height={H - 2} />
          </clipPath>
        </defs>
        {/* Hatch fill */}
        <g clipPath="url(#grid-box-clip)">{hatchLines}</g>
        {/* Outer box */}
        <rect
          x={sw / 2}
          y={sw / 2}
          width={W - sw}
          height={H - sw}
          fill="none"
          stroke={stroke}
          strokeWidth={sw}
        />
      </svg>

      <Handle
        type="source"
        position={Position.Bottom}
        id="elec-out"
        style={{ opacity: 0, left: '50%', transform: 'translateX(-50%)', top: H, bottom: 'auto' }}
      />
      {d.resultOverlay && (
        <div className="pointer-events-none absolute left-1/2 top-full -translate-x-1/2">
          <NodeResultBadge overlay={d.resultOverlay} compact />
        </div>
      )}
    </div>
  )
})
