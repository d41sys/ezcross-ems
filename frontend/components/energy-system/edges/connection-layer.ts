export type EnergyCarrier = 'electricity' | 'heat' | 'conductor' | 'heat-conductor'

export interface EnergyEdgePoint {
  x: number
  y: number
}

export interface EnergyEdgeLabelPointInput {
  source: EnergyEdgePoint
  target: EnergyEdgePoint
  waypoints?: EnergyEdgePoint[]
}

export interface EnergyEdgeVisualPolicy {
  stroke: string
  glow: string
  labelClass: string
  width: number
}

const CARRIER_VISUALS: Record<EnergyCarrier, EnergyEdgeVisualPolicy> = {
  electricity: {
    stroke: 'var(--success-solid)',
    glow: 'color-mix(in srgb, var(--success-solid) 30%, transparent)',
    labelClass: 'border border-(--success-border) bg-(--success-surface) text-(--success-foreground)',
    width: 1.5,
  },
  heat: {
    stroke: 'var(--danger-solid)',
    glow: 'color-mix(in srgb, var(--danger-solid) 28%, transparent)',
    labelClass: 'border border-(--danger-border) bg-(--danger-surface) text-(--danger-foreground)',
    width: 2,
  },
  conductor: {
    stroke: 'var(--text-muted)',
    glow: 'color-mix(in srgb, var(--text-muted) 14%, transparent)',
    labelClass: 'border border-(--border-subtle) bg-(--surface-bg) text-(--text-soft)',
    width: 2,
  },
  'heat-conductor': {
    stroke: 'var(--danger-solid)',
    glow: 'color-mix(in srgb, var(--danger-solid) 14%, transparent)',
    labelClass: 'border border-(--danger-border) bg-(--danger-surface) text-(--danger-foreground)',
    width: 3,
  },
}

export function getEnergyEdgeVisualPolicy(
  carrier: EnergyCarrier,
  selected = false,
): EnergyEdgeVisualPolicy {
  const base = CARRIER_VISUALS[carrier] ?? CARRIER_VISUALS.electricity
  if (!selected) {
    return base
  }

  return {
    ...base,
    stroke: 'var(--interactive-primary-bg)',
    glow: 'color-mix(in srgb, var(--interactive-primary-bg) 18%, transparent)',
    width: Math.max(base.width + 2, 3.5),
  }
}

export interface BusBarSpan {
  left: number
  right: number
}

interface FeederEnds {
  sourceX: number
  targetX: number
  sourcePosition: string
  targetPosition: string
  /** Horizontal extent of the source node when it is a bus bar. */
  sourceBar?: BusBarSpan | null
  /** Horizontal extent of the target node when it is a bus bar. */
  targetBar?: BusBarSpan | null
}

/**
 * A feeder that hangs from a bus bar's underside, or lands on its top, meets the bar at the x of the
 * equipment at its other end, so it drops straight down instead of slanting away from one of the bar's
 * fixed handles. Past the bar's end it meets the bar at that end, and the orthogonal path steps across.
 */
export function alignFeederToBus({
  sourceX,
  targetX,
  sourcePosition,
  targetPosition,
  sourceBar,
  targetBar,
}: FeederEnds): { sourceX: number; targetX: number } {
  if (sourcePosition !== 'bottom' || targetPosition !== 'top') return { sourceX, targetX }
  const alignedSourceX = sourceBar ? Math.min(Math.max(targetX, sourceBar.left), sourceBar.right) : sourceX
  const alignedTargetX = targetBar ? Math.min(Math.max(alignedSourceX, targetBar.left), targetBar.right) : targetX
  return { sourceX: alignedSourceX, targetX: alignedTargetX }
}

function distanceBetween(a: EnergyEdgePoint, b: EnergyEdgePoint): number {
  return Math.hypot(b.x - a.x, b.y - a.y)
}

function interpolatePoint(
  start: EnergyEdgePoint,
  end: EnergyEdgePoint,
  distance: number,
): EnergyEdgePoint {
  const segmentLength = distanceBetween(start, end)
  if (segmentLength === 0) {
    return start
  }
  const ratio = distance / segmentLength
  return {
    x: start.x + (end.x - start.x) * ratio,
    y: start.y + (end.y - start.y) * ratio,
  }
}

export function getEnergyEdgeLabelPoint({
  source,
  target,
  waypoints = [],
}: EnergyEdgeLabelPointInput): EnergyEdgePoint {
  const points = [source, ...waypoints, target]
  const segments = points.slice(0, -1).map((point, index) => ({
    start: point,
    end: points[index + 1],
    length: distanceBetween(point, points[index + 1]),
  }))
  const totalLength = segments.reduce((sum, segment) => sum + segment.length, 0)
  if (totalLength === 0) {
    return source
  }

  let remaining = totalLength / 2
  for (const segment of segments) {
    if (remaining <= segment.length) {
      return interpolatePoint(segment.start, segment.end, remaining)
    }
    remaining -= segment.length
  }

  return target
}
