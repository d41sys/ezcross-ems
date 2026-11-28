'use client'

import { memo } from 'react'
import { Handle, NodeResizer, Position, type NodeProps } from '@xyflow/react'

interface BusBarData extends Record<string, unknown> {
  carrier?: 'electricity' | 'heat'
  arrowLeft?: boolean
  arrowRight?: boolean
  topHandles?: BusBarHandle[]
  bottomHandles?: BusBarHandle[]
}

interface BusBarHandle {
  id: string
  pct: number
}

const DEFAULT_TOP_HANDLES: BusBarHandle[] = [
  { id: 'top-left', pct: 0.2 },
  { id: 'top-center', pct: 0.5 },
  { id: 'top-right', pct: 0.8 },
]

const DEFAULT_BOTTOM_HANDLES: BusBarHandle[] = [
  { id: 'bottom-left', pct: 0.2 },
  { id: 'bottom-center', pct: 0.5 },
  { id: 'bottom-right', pct: 0.8 },
]

const BAR_H = 6
const ARROW_W = 10

export const BusBarNode = memo(function BusBarNode({ data, selected }: NodeProps) {
  const d = (data as BusBarData | undefined) ?? {}
  const color = d.carrier === 'heat' ? 'var(--node-heat-demand)' : 'var(--text-soft)'
  const fill = selected ? 'var(--interactive-primary-bg)' : color
  const topHandles = d.topHandles ?? DEFAULT_TOP_HANDLES
  const bottomHandles = d.bottomHandles ?? DEFAULT_BOTTOM_HANDLES
  return (
    <div style={{ position: 'relative', height: BAR_H, width: '100%', userSelect: 'none' }}>
      <NodeResizer
        isVisible={selected}
        minWidth={40}
        handleStyle={{ width: 8, height: 8, borderRadius: 2, background: 'var(--interactive-primary-bg)', border: 'none' }}
        lineStyle={{ borderColor: 'var(--interactive-primary-bg)', borderWidth: 1 }}
        shouldResize={(_, params) => params.direction[1] === 0}
      />
      {/* Bus bar body */}
      <div style={{ position: 'absolute', inset: 0, backgroundColor: fill, borderRadius: 1 }} />

      {/* Left continuation arrow */}
      {d.arrowLeft && (
        <svg
          style={{ position: 'absolute', left: -ARROW_W, top: -(ARROW_W - BAR_H) / 2 }}
          width={ARROW_W} height={ARROW_W}
          aria-hidden="true"
        >
          <polygon points={`${ARROW_W},0 0,${ARROW_W / 2} ${ARROW_W},${ARROW_W}`} fill={fill} />
        </svg>
      )}

      {/* Right continuation arrow */}
      {d.arrowRight && (
        <svg
          style={{ position: 'absolute', right: -ARROW_W, top: -(ARROW_W - BAR_H) / 2 }}
          width={ARROW_W} height={ARROW_W}
          aria-hidden="true"
        >
          <polygon points={`0,0 ${ARROW_W},${ARROW_W / 2} 0,${ARROW_W}`} fill={fill} />
        </svg>
      )}

      {topHandles.map((handle) => (
        <Handle
          key={handle.id}
          id={handle.id}
          type="target"
          position={Position.Top}
          style={{ opacity: 1, width: 2, height: 2, minWidth: 0, minHeight: 0, left: `${handle.pct * 100}%`, top: 0, bottom: 'auto', transform: 'translateX(-50%)', background: 'var(--text-soft)', border: 'none', borderRadius: 0 }}
        />
      ))}
      {bottomHandles.map((handle) => (
        <Handle
          key={handle.id}
          id={handle.id}
          type="source"
          position={Position.Bottom}
          style={{ opacity: 1, width: 2, height: 2, minWidth: 0, minHeight: 0, left: `${handle.pct * 100}%`, top: BAR_H - 2, bottom: 'auto', transform: 'translateX(-50%)', background: 'var(--text-soft)', border: 'none', borderRadius: 0 }}
        />
      ))}
    </div>
  )
})
