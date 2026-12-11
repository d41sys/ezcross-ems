import { describe, it, expect } from 'vitest'
import { arrangeInGrid, connectInChain, distributeEvenly } from '@/lib/bulk-operations'
import type { GridCanvasPosition } from '@/types/environment-metadata'

describe('connectInChain', () => {
  it('returns an empty array for empty or single-node selections', () => {
    expect(connectInChain([], {})).toEqual([])
    expect(connectInChain(['b1'], { b1: { x: 10, y: 20 } })).toEqual([])
  })

  it('sorts nodes left-to-right by X position and computes distances using gridScale', () => {
    const positions: Record<string, GridCanvasPosition> = {
      'building-3': { x: 30, y: 0 },
      'building-1': { x: 0, y: 0 },
      'building-2': { x: 10, y: 0 },
    }

    const edges = connectInChain(['building-3', 'building-1', 'building-2'], positions, 5)

    expect(edges).toEqual([
      {
        id: 'custom-building-1-building-2',
        source: 'building-1',
        sourceHandle: 'bottom',
        target: 'building-2',
        targetHandle: 'top',
        distance_meters: 50,
      },
      {
        id: 'custom-building-2-building-3',
        source: 'building-2',
        sourceHandle: 'bottom',
        target: 'building-3',
        targetHandle: 'top',
        distance_meters: 100,
      },
    ])
  })

  it('breaks identical X ties deterministically by Y position and defaults gridScale to 10', () => {
    const positions: Record<string, GridCanvasPosition> = {
      bottom: { x: 5, y: 12 },
      top: { x: 5, y: 0 },
    }

    const edges = connectInChain(['bottom', 'top'], positions)

    expect(edges).toHaveLength(1)
    expect(edges[0]).toMatchObject({
      id: 'custom-top-bottom',
      source: 'top',
      target: 'bottom',
      distance_meters: 120,
    })
  })

  it('deduplicates repeated node IDs to prevent self-loops and duplicate edges', () => {
    const positions: Record<string, GridCanvasPosition> = {
      a: { x: 0, y: 0 },
      b: { x: 3, y: 4 },
    }

    expect(connectInChain(['a', 'a'], positions)).toEqual([])

    const edges = connectInChain(['b', 'a', 'b', 'a'], positions, 10)
    expect(edges).toHaveLength(1)
    expect(edges[0]).toMatchObject({
      id: 'custom-a-b',
      source: 'a',
      target: 'b',
      distance_meters: 50,
    })
  })

  it('maintains strict weak ordering when an unpositioned node sits between positioned nodes', () => {
    const positions: Record<string, GridCanvasPosition> = {
      right: { x: 20, y: 0 },
      left: { x: 0, y: 0 },
    }

    const edges = connectInChain(['right', 'missing', 'left'], positions, 10)

    expect(edges).toHaveLength(2)
    expect(edges[0]).toMatchObject({
      source: 'left',
      target: 'right',
      distance_meters: 200,
    })
    expect(edges[1]).toMatchObject({
      source: 'right',
      target: 'missing',
      distance_meters: undefined,
    })
  })

  it('leaves distance_meters undefined when positions or gridScale are non-finite or invalid', () => {
    const positions: Record<string, GridCanvasPosition> = {
      a: { x: 0, y: 0 },
      b: { x: 10, y: 0 },
      bad: { x: Number.NaN, y: 5 },
    }

    const negativeScaleEdges = connectInChain(['a', 'b'], positions, -10)
    expect(negativeScaleEdges).toHaveLength(1)
    expect(negativeScaleEdges[0].distance_meters).toBeUndefined()

    const nanCoordEdges = connectInChain(['b', 'bad', 'a'], positions, 10)
    expect(nanCoordEdges[0]).toMatchObject({ source: 'a', target: 'b', distance_meters: 100 })
    expect(nanCoordEdges[1]).toMatchObject({ source: 'b', target: 'bad', distance_meters: undefined })
  })

  it('does not mutate the caller nodeIds array', () => {
    const input = ['b', 'a']
    connectInChain(input, { a: { x: 0, y: 0 }, b: { x: 10, y: 0 } })
    expect(input).toEqual(['b', 'a'])
  })
})

describe('arrangeInGrid', () => {
  it('returns an empty map for empty input or when no selected nodes have finite positions', () => {
    expect(arrangeInGrid([], {})).toEqual({})
    expect(arrangeInGrid(['a', 'b'], {})).toEqual({})
    expect(arrangeInGrid(['a'], { a: { x: Number.NaN, y: 10 } })).toEqual({})
  })

  it('keeps a single positioned node at its own coordinates', () => {
    const result = arrangeInGrid(['a'], { a: { x: 42, y: -15 } })
    expect(result).toEqual({ a: { x: 42, y: -15 } })
  })

  it('arranges 4 nodes in a 2x2 grid centered on their centroid with custom spacing', () => {
    const positions: Record<string, GridCanvasPosition> = {
      n1: { x: 0, y: 0 },
      n2: { x: 200, y: 0 },
      n3: { x: 0, y: 200 },
      n4: { x: 200, y: 200 },
    }

    const result = arrangeInGrid(['n1', 'n2', 'n3', 'n4'], positions, 100)

    // Centroid is (100, 100), 2x2 grid with spacing 100 -> offset (50, 50)
    expect(result).toEqual({
      n1: { x: 50, y: 50 },
      n2: { x: 150, y: 50 },
      n3: { x: 50, y: 150 },
      n4: { x: 150, y: 150 },
    })
  })

  it('handles non-square node counts (3 nodes -> 2 columns x 2 rows) with default spacing', () => {
    const positions: Record<string, GridCanvasPosition> = {
      n1: { x: 100, y: 100 },
      n2: { x: 100, y: 100 },
      n3: { x: 100, y: 100 },
    }

    const result = arrangeInGrid(['n1', 'n2', 'n3'], positions)

    // Centroid (100, 100), default spacing 120, cols=2, rows=2 -> offset (40, 40)
    expect(result).toEqual({
      n1: { x: 40, y: 40 },
      n2: { x: 160, y: 40 },
      n3: { x: 40, y: 160 },
    })
  })

  it('deduplicates repeated node IDs so centroid and grid dimensions are not skewed', () => {
    const positions: Record<string, GridCanvasPosition> = {
      a: { x: 0, y: 0 },
      b: { x: 100, y: 0 },
    }

    const result = arrangeInGrid(['a', 'a', 'b'], positions, 100)

    // Unique nodes: ['a', 'b'], centroid (50, 0), cols=2, rows=1 -> offset (0, 0)
    expect(Object.keys(result)).toEqual(['a', 'b'])
    expect(result).toEqual({
      a: { x: 0, y: 0 },
      b: { x: 100, y: 0 },
    })
  })

  it('ignores non-finite coordinates when computing centroid and falls back on invalid spacing', () => {
    const positions: Record<string, GridCanvasPosition> = {
      good1: { x: 0, y: 0 },
      good2: { x: 200, y: 0 },
      bad: { x: Number.NaN, y: Number.POSITIVE_INFINITY },
    }

    const result = arrangeInGrid(['good1', 'good2', 'bad'], positions, -50)

    // Centroid from good1 & good2 is (100, 0), fallback spacing = 120, 3 nodes -> 2x2 grid
    expect(result.good1).toEqual({ x: 40, y: -60 })
    expect(result.good2).toEqual({ x: 160, y: -60 })
    expect(result.bad).toEqual({ x: 40, y: 60 })
  })

  it('allows zero spacing to collapse all selected nodes onto their centroid', () => {
    const result = arrangeInGrid(
      ['a', 'b'],
      { a: { x: 10, y: 20 }, b: { x: 30, y: 40 } },
      0,
    )
    expect(result).toEqual({
      a: { x: 20, y: 30 },
      b: { x: 20, y: 30 },
    })
  })
})

describe('distributeEvenly', () => {
  it('returns an empty map when fewer than 3 unique valid nodes are provided', () => {
    const positions: Record<string, GridCanvasPosition> = {
      a: { x: 0, y: 0 },
      b: { x: 100, y: 0 },
      bad: { x: Number.NaN, y: 0 },
    }

    expect(distributeEvenly([], positions)).toEqual({})
    expect(distributeEvenly(['a', 'b'], positions)).toEqual({})
    expect(distributeEvenly(['a', 'b', 'a'], positions)).toEqual({})
    expect(distributeEvenly(['a', 'b', 'missing'], positions)).toEqual({})
    expect(distributeEvenly(['a', 'b', 'bad'], positions)).toEqual({})
  })

  it('distributes horizontally when X spread >= Y spread and preserves each node Y', () => {
    const positions: Record<string, GridCanvasPosition> = {
      right: { x: 300, y: 40 },
      mid: { x: 30, y: 25 },
      left: { x: 0, y: 10 },
      mid2: { x: 290, y: 35 },
    }

    const result = distributeEvenly(['right', 'mid', 'left', 'mid2'], positions)

    expect(result).toEqual({
      left: { x: 0, y: 10 },
      mid: { x: 100, y: 25 },
      mid2: { x: 200, y: 35 },
      right: { x: 300, y: 40 },
    })
  })

  it('distributes vertically when Y spread > X spread and preserves each node X', () => {
    const positions: Record<string, GridCanvasPosition> = {
      top: { x: 10, y: 0 },
      mid: { x: 20, y: 15 },
      bottom: { x: 30, y: 200 },
    }

    const result = distributeEvenly(['bottom', 'top', 'mid'], positions)

    expect(result).toEqual({
      top: { x: 10, y: 0 },
      mid: { x: 20, y: 100 },
      bottom: { x: 30, y: 200 },
    })
  })

  it('skips missing and non-finite nodes while evenly distributing remaining 3+ valid nodes', () => {
    const positions: Record<string, GridCanvasPosition> = {
      a: { x: 0, y: 5 },
      b: { x: 10, y: 5 },
      c: { x: 100, y: 5 },
      broken: { x: Number.POSITIVE_INFINITY, y: 5 },
    }

    const result = distributeEvenly(['a', 'b', 'c', 'missing', 'broken'], positions)

    expect(result).toEqual({
      a: { x: 0, y: 5 },
      b: { x: 50, y: 5 },
      c: { x: 100, y: 5 },
    })
  })

  it('handles coincident nodes with zero spread without producing NaN', () => {
    const positions: Record<string, GridCanvasPosition> = {
      a: { x: 50, y: 50 },
      b: { x: 50, y: 50 },
      c: { x: 50, y: 50 },
    }

    const result = distributeEvenly(['a', 'b', 'c'], positions)

    expect(result).toEqual({
      a: { x: 50, y: 50 },
      b: { x: 50, y: 50 },
      c: { x: 50, y: 50 },
    })
  })
})
