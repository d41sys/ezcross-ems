'use client'

import { useViewport } from '@xyflow/react'
import type { XYPosition } from '@xyflow/react'

export interface AlignmentGuide {
  type: 'vertical' | 'horizontal'
  position: number // flow coordinate of the guide line
}

export interface SnapResult {
  position: XYPosition  // snapped position (safe to use only on drag-end)
  guides: AlignmentGuide[]
}

/**
 * Tracks which guide is currently "held" so hysteresis can apply.
 * offset = dragged.position.axis - dragEdge (allows rehydrating which edge triggered the snap)
 */
export interface ActiveSnap {
  x: { guide: number; offset: number } | null
  y: { guide: number; offset: number } | null
}

interface NodeLike {
  id: string
  position: XYPosition
  measured?: { width: number; height: number }
}

// Screen-space thresholds — feel the same at any zoom level.
const SNAP_ENTER_PX = 8   // px to activate a new snap
const SNAP_EXIT_PX  = 20  // px to release an active snap (sticky zone)

const GUIDE_COLOR = 'var(--status-violet)'
const GUIDE_GLOW = '0 0 5px color-mix(in srgb, var(--status-violet) 60%, transparent)'

export const EMPTY_ACTIVE_SNAP: ActiveSnap = { x: null, y: null }

function nodeEdgesX(node: NodeLike): number[] {
  const w = node.measured?.width ?? 80
  return [node.position.x, node.position.x + w / 2, node.position.x + w]
}

function nodeEdgesY(node: NodeLike): number[] {
  const h = node.measured?.height ?? 64
  return [node.position.y, node.position.y + h / 2, node.position.y + h]
}

/**
 * Compute alignment guides with hysteresis:
 * - An active snap stays locked until the aligned edge moves > SNAP_EXIT_PX from the guide.
 * - A new snap only activates when an edge comes within SNAP_ENTER_PX of a guide.
 *
 * Call this on every onNodeDrag tick (visual-only — don't setNodes during drag).
 * On dragStop, use result.position with setNodes for a jitter-free final snap.
 */
export function computeSnapResult(
  dragged: NodeLike,
  allNodes: NodeLike[],
  zoom: number,
  activeSnap: ActiveSnap,
): { result: SnapResult; nextActiveSnap: ActiveSnap } {
  const enterThreshold = SNAP_ENTER_PX / zoom
  const exitThreshold  = SNAP_EXIT_PX  / zoom

  const dX = nodeEdgesX(dragged)
  const dY = nodeEdgesY(dragged)

  // --- X axis ---
  let bestX: { guide: number; offset: number; delta: number } | null = null

  if (activeSnap.x) {
    // Keep the locked guide until the aligned edge moves beyond the exit threshold.
    const { guide, offset } = activeSnap.x
    const edgePos = dragged.position.x + offset
    const delta   = Math.abs(edgePos - guide)
    if (delta <= exitThreshold) {
      bestX = { guide, offset, delta }
    }
    // Beyond exit threshold: bestX stays null → fall through to fresh search.
  }

  if (!bestX) {
    for (const node of allNodes) {
      if (node.id === dragged.id) continue
      const nX = nodeEdgesX(node)
      for (let di = 0; di < dX.length; di++) {
        for (let ni = 0; ni < nX.length; ni++) {
          const delta = Math.abs(dX[di] - nX[ni])
          if (delta <= enterThreshold && (!bestX || delta < bestX.delta)) {
            bestX = { guide: nX[ni], offset: dX[di] - dragged.position.x, delta }
          }
        }
      }
    }
  }

  // --- Y axis ---
  let bestY: { guide: number; offset: number; delta: number } | null = null

  if (activeSnap.y) {
    const { guide, offset } = activeSnap.y
    const edgePos = dragged.position.y + offset
    const delta   = Math.abs(edgePos - guide)
    if (delta <= exitThreshold) {
      bestY = { guide, offset, delta }
    }
  }

  if (!bestY) {
    for (const node of allNodes) {
      if (node.id === dragged.id) continue
      const nY = nodeEdgesY(node)
      for (let di = 0; di < dY.length; di++) {
        for (let ni = 0; ni < nY.length; ni++) {
          const delta = Math.abs(dY[di] - nY[ni])
          if (delta <= enterThreshold && (!bestY || delta < bestY.delta)) {
            bestY = { guide: nY[ni], offset: dY[di] - dragged.position.y, delta }
          }
        }
      }
    }
  }

  // --- Build result ---
  const guides: AlignmentGuide[] = []
  const position: XYPosition = { ...dragged.position }

  if (bestX) {
    position.x = bestX.guide - bestX.offset
    guides.push({ type: 'vertical', position: bestX.guide })
  }
  if (bestY) {
    position.y = bestY.guide - bestY.offset
    guides.push({ type: 'horizontal', position: bestY.guide })
  }

  return {
    result: { position, guides },
    nextActiveSnap: {
      x: bestX ? { guide: bestX.guide, offset: bestX.offset } : null,
      y: bestY ? { guide: bestY.guide, offset: bestY.offset } : null,
    },
  }
}

/** Rendered inside <ReactFlow> so useViewport() has the correct context. */
export function AlignmentGuides({ guides }: { guides: AlignmentGuide[] }) {
  const { x: vpX, y: vpY, zoom } = useViewport()

  if (guides.length === 0) return null

  return (
    <div className="pointer-events-none absolute inset-0" style={{ zIndex: 1000, overflow: 'visible' }}>
      {guides.map((guide, i) => {
        if (guide.type === 'vertical') {
          const sx = Math.round(guide.position * zoom + vpX)
          return (
            <div
              key={`v-${i}`}
              style={{
                position: 'absolute',
                left: sx,
                top: 0,
                bottom: 0,
                width: 1,
                background: GUIDE_COLOR,
                boxShadow: GUIDE_GLOW,
              }}
            />
          )
        }
        const sy = Math.round(guide.position * zoom + vpY)
        return (
          <div
            key={`h-${i}`}
            style={{
              position: 'absolute',
              top: sy,
              left: 0,
              right: 0,
              height: 1,
              background: GUIDE_COLOR,
              boxShadow: GUIDE_GLOW,
            }}
          />
        )
      })}
    </div>
  )
}
