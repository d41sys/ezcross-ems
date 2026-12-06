import { describe, it, expect } from 'vitest'
import {
  calculateDistance,
  calculateEdgeDistance,
  formatDistance,
} from '@/lib/spatial-utils'
import { generateSuggestions } from '@/lib/spatial-suggestions'
import type { GridCanvasCustomEdge, GridCanvasState } from '@/types/environment-metadata'

function makeCanvasState(overrides: Partial<GridCanvasState> = {}): GridCanvasState {
  return {
    version: 2,
    layoutVersion: 3,
    buildingNodePositions: {},
    nodePositions: {},
    nodeSizes: {},
    customEdges: [],
    deletedEdgeIds: [],
    deletedNodeIds: [],
    expandedBuildingId: null,
    selectedTool: 'select',
    annotations: [],
    ...overrides,
  }
}

describe('spatial-utils', () => {
  describe('calculateDistance', () => {
    it('computes Euclidean distance scaled by default gridScaleMeters (10)', () => {
      expect(calculateDistance({ x: 0, y: 0 }, { x: 3, y: 4 })).toBe(50)
    })

    it('supports custom gridScaleMeters, negative coordinates, and zero distance', () => {
      expect(calculateDistance({ x: -3, y: -4 }, { x: 0, y: 0 }, 2.5)).toBe(12.5)
      expect(calculateDistance({ x: 7, y: 9 }, { x: 7, y: 9 }, 15)).toBe(0)
      expect(calculateDistance({ x: 0, y: 0 }, { x: 10, y: 10 }, 0)).toBe(0)
    })

    it('returns NaN for non-finite coordinates or negative/non-finite scale', () => {
      expect(Number.isNaN(calculateDistance({ x: Number.NaN, y: 0 }, { x: 1, y: 1 }))).toBe(true)
      expect(Number.isNaN(calculateDistance({ x: 0, y: 0 }, { x: Number.POSITIVE_INFINITY, y: 1 }))).toBe(true)
      expect(Number.isNaN(calculateDistance({ x: 0, y: 0 }, { x: 3, y: 4 }, -5))).toBe(true)
      expect(Number.isNaN(calculateDistance({ x: 0, y: 0 }, { x: 3, y: 4 }, Number.NaN))).toBe(true)
      expect(Number.isNaN(calculateDistance({ x: 0, y: 0 }, { x: 3, y: 4 }, Number.POSITIVE_INFINITY))).toBe(true)
    })
  })

  describe('formatDistance', () => {
    it('formats distances below 1000m as rounded meters', () => {
      expect(formatDistance(0)).toBe('0m')
      expect(formatDistance(42.4)).toBe('42m')
      expect(formatDistance(42.6)).toBe('43m')
      expect(formatDistance(999.4)).toBe('999m')
    })

    it('formats 1000m and values rounding up to 1000m in kilometers with two decimals', () => {
      expect(formatDistance(999.6)).toBe('1.00km')
      expect(formatDistance(1000)).toBe('1.00km')
      expect(formatDistance(1550)).toBe('1.55km')
      expect(formatDistance(12345)).toBe('12.35km')
    })

    it('guards negative, NaN, and Infinity values cleanly as 0m', () => {
      expect(formatDistance(-50)).toBe('0m')
      expect(formatDistance(Number.NaN)).toBe('0m')
      expect(formatDistance(Number.POSITIVE_INFINITY)).toBe('0m')
      expect(formatDistance(Number.NEGATIVE_INFINITY)).toBe('0m')
    })
  })

  describe('calculateEdgeDistance', () => {
    const baseEdge: GridCanvasCustomEdge = {
      id: 'edge-1',
      source: 'building-1',
      sourceHandle: 'bottom',
      target: 'building-2',
      targetHandle: 'top',
      label: 'Feeder A',
    }

    it('returns a new edge with distance_meters populated when both node positions exist', () => {
      const updated = calculateEdgeDistance(
        baseEdge,
        {
          'building-1': { x: 0, y: 0 },
          'building-2': { x: 6, y: 8 },
        },
        15,
      )

      expect(updated).not.toBe(baseEdge)
      expect(updated).toEqual({
        ...baseEdge,
        distance_meters: 150,
      })
    })

    it('returns the original edge unchanged when a node position is missing or invalid', () => {
      const missingTarget = calculateEdgeDistance(baseEdge, { 'building-1': { x: 0, y: 0 } })
      expect(missingTarget).toBe(baseEdge)

      const nanTarget = calculateEdgeDistance(baseEdge, {
        'building-1': { x: 0, y: 0 },
        'building-2': { x: Number.NaN, y: 5 },
      })
      expect(nanTarget).toBe(baseEdge)

      const negativeScale = calculateEdgeDistance(
        baseEdge,
        {
          'building-1': { x: 0, y: 0 },
          'building-2': { x: 3, y: 4 },
        },
        -10,
      )
      expect(negativeScale).toBe(baseEdge)
    })
  })
})

describe('spatial-suggestions', () => {
  it('returns an empty list for empty buildings and no edges', () => {
    expect(generateSuggestions([], makeCanvasState())).toEqual([])
  })

  it('flags a single unconnected building as an islanded error without connection suggestions', () => {
    const state = makeCanvasState({
      buildingNodePositions: { 'building-1': { x: 0, y: 0 } },
    })

    const suggestions = generateSuggestions([{ id: 1, name: 'HQ' }], state)

    expect(suggestions).toEqual([
      {
        id: 'islanded-1',
        type: 'validation',
        severity: 'error',
        title: 'Building not connected',
        description: 'HQ has no connections to the network',
        nodeIds: ['building-1'],
      },
    ])
  })

  it('suggests connecting nearby unconnected buildings (<= 100m) and ignores pairs > 100m or already connected', () => {
    const buildings = [
      { id: 1, name: 'North' },
      { id: 2, name: 'Center' },
      { id: 3, name: 'South' },
      { id: 4, name: 'Far' },
    ]
    const state = makeCanvasState({
      grid_scale_meters: 10,
      buildingNodePositions: {
        'building-1': { x: 0, y: 0 },
        'building-2': { x: 10, y: 0 }, // exactly 100m from 1 -> suggest
        'building-3': { x: 5, y: 0 }, // 50m from 1 & 2, connected to 1
        'building-4': { x: 25, y: 0 }, // 150m from 2 -> too far
      },
      customEdges: [
        {
          id: 'e-1-3',
          source: 'building-1',
          sourceHandle: 'bottom',
          target: 'building-3',
          targetHandle: 'top',
          distance_meters: 50,
        },
      ],
    })

    const suggestions = generateSuggestions(buildings, state)
    const connectionIds = suggestions.filter((s) => s.type === 'connection').map((s) => s.id)

    expect(connectionIds).toEqual(['connect-1-2', 'connect-2-3'])
    const connect12 = suggestions.find((s) => s.id === 'connect-1-2')
    expect(connect12).toMatchObject({
      type: 'connection',
      severity: 'info',
      description: 'North and Center are 100m apart',
      nodeIds: ['building-1', 'building-2'],
      action: {
        label: 'Connect',
        type: 'connect',
        sourceId: 'building-1',
        targetId: 'building-2',
      },
    })
  })

  it('emits long cable warnings strictly above 300m and sorts errors before warnings before info', () => {
    const buildings = [
      { id: 1, name: 'A' },
      { id: 2, name: 'B' },
      { id: 3, name: 'C' },
    ]
    const state = makeCanvasState({
      buildingNodePositions: {
        'building-1': { x: 0, y: 0 },
        'building-2': { x: 5, y: 0 }, // 50m from 1 -> nearby info
        'building-3': { x: 50, y: 0 },
      },
      customEdges: [
        {
          id: 'exact-300',
          source: 'building-1',
          sourceHandle: 'bottom',
          target: 'building-3',
          targetHandle: 'top',
          distance_meters: 300, // boundary: NOT warned
        },
        {
          id: 'over-300',
          source: 'building-3',
          sourceHandle: 'bottom',
          target: 'grid-1',
          targetHandle: 'top',
          distance_meters: 1250, // > 300m -> warned as 1.25km
        },
      ],
    })

    const suggestions = generateSuggestions(buildings, state)

    expect(suggestions.map((s) => `${s.severity}:${s.id}`)).toEqual([
      'error:islanded-2',
      'warning:long-cable-over-300',
      'info:connect-1-2',
    ])
    expect(suggestions[1].description).toBe('1.25km — consider an intermediate transformer')
  })

  it('respects dismissedIds including reversed building pair IDs and merges nodePositions over buildingNodePositions', () => {
    const buildings = [
      { id: 2, name: 'West' },
      { id: 1, name: 'East' },
    ]
    const state = makeCanvasState({
      buildingNodePositions: {
        'building-1': { x: 0, y: 0 },
        'building-2': { x: 50, y: 0 }, // far in buildingNodePositions
      },
      nodePositions: {
        'building-2': { x: 4, y: 0 }, // overridden to 40m away
      },
      customEdges: [
        {
          id: 'long-1',
          source: 'building-1',
          sourceHandle: 'bottom',
          target: 'grid-1',
          targetHandle: 'top',
          distance_meters: 450,
        },
      ],
    })

    // Without dismissals: canonical connect-1-2, long-cable-long-1, islanded-2
    const active = generateSuggestions(buildings, state)
    expect(active.map((s) => s.id)).toEqual(['islanded-2', 'long-cable-long-1', 'connect-1-2'])

    // Dismissing with reversed connect-2-1 still suppresses connect-1-2
    const filtered = generateSuggestions(buildings, state, [
      'connect-2-1',
      'long-cable-long-1',
      'islanded-2',
    ])
    expect(filtered).toEqual([])
  })

  it('guards against NaN/Infinity positions, invalid grid_scale_meters, self-loops, and duplicate buildings', () => {
    const buildings = [
      { id: 1, name: 'Alpha' },
      { id: 1, name: 'Alpha Duplicate' },
      { id: 2, name: 'Beta' },
    ]
    const state = makeCanvasState({
      grid_scale_meters: -20, // invalid -> falls back to 10
      buildingNodePositions: {
        'building-1': { x: Number.NaN, y: 0 },
        'building-2': { x: 5, y: 0 },
      },
      customEdges: [
        {
          id: 'self-loop',
          source: 'building-2',
          sourceHandle: 'bottom',
          target: 'building-2',
          targetHandle: 'top',
          distance_meters: 0,
        },
        {
          id: 'inf-edge',
          source: 'grid-1',
          sourceHandle: 'bottom',
          target: 'grid-2',
          targetHandle: 'top',
          distance_meters: Number.POSITIVE_INFINITY,
        },
      ],
    })

    const suggestions = generateSuggestions(buildings, state)

    // No NaN connection suggestion, no Infinity cable warning, no duplicate islanded-1,
    // and self-loop does not prevent islanded-2 from being reported.
    expect(suggestions.map((s) => s.id)).toEqual(['islanded-1', 'islanded-2'])
  })
})
