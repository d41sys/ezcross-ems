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
