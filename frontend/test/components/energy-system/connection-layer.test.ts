import { describe, expect, it } from 'vitest'

import {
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
})
