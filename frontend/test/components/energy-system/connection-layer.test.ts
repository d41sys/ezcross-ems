import { describe, expect, it } from 'vitest'

import {
  alignFeederToBus,
  getEnergyEdgeLabelPoint,
  getEnergyEdgeVisualPolicy,
} from '@/components/energy-system/edges/connection-layer'

describe('energy edge connection layer', () => {
  it('highlights a selected edge with a wider, token-backed stroke', () => {
    const base = getEnergyEdgeVisualPolicy('conductor')
    const selected = getEnergyEdgeVisualPolicy('conductor', true)

    expect(selected.stroke).not.toBe(base.stroke)
    expect(selected.stroke).toMatch(/^var\(--/)
    expect(selected.width).toBeGreaterThan(base.width)
    expect(JSON.stringify(selected)).not.toMatch(/#[0-9a-fA-F]{3,8}/)
  })

  it('places waypoint labels at the midpoint of the full route geometry', () => {
    const labelPoint = getEnergyEdgeLabelPoint({
      source: { x: 0, y: 0 },
      target: { x: 80, y: 40 },
      waypoints: [{ x: 80, y: 0 }],
    })

    expect(labelPoint).toEqual({ x: 60, y: 0 })
  })

  it('drops a feeder straight down from the bus bar at the x of the equipment it feeds', () => {
    const aligned = alignFeederToBus({
      sourceX: 120, targetX: 560, sourcePosition: 'bottom', targetPosition: 'top',
      sourceBar: { left: 0, right: 800 },
    })

    expect(aligned).toEqual({ sourceX: 560, targetX: 560 })
  })

  it('meets the bus bar at its end when the equipment sits beyond it, and leaves sideways links alone', () => {
    expect(alignFeederToBus({
      sourceX: 120, targetX: 900, sourcePosition: 'bottom', targetPosition: 'top',
      sourceBar: { left: 0, right: 800 },
    })).toEqual({ sourceX: 800, targetX: 900 })

    expect(alignFeederToBus({
      sourceX: 120, targetX: 560, sourcePosition: 'right', targetPosition: 'left',
      sourceBar: { left: 0, right: 800 },
    })).toEqual({ sourceX: 120, targetX: 560 })
  })

  it('lands a feeder on the top of a bus bar at the x it comes from', () => {
    const aligned = alignFeederToBus({
      sourceX: 300, targetX: 40, sourcePosition: 'bottom', targetPosition: 'top',
      targetBar: { left: 0, right: 600 },
    })

    expect(aligned).toEqual({ sourceX: 300, targetX: 300 })
  })
})
