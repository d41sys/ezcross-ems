import { describe, expect, it } from 'vitest'

import {
  buildTopologyEdgeLabels,
  buildTopologyTree,
  filterTopologyTree,
  getTopologyDiagnostics,
  layoutPowerDiagram,
  layoutTopologyTree,
  resolveFeederCables,
} from '@/lib/network-topology'
import type { GridCanvasCustomEdge } from '@/lib/environment-metadata'

function makeEdge(
  id: string,
  source: string,
  target: string,
  overrides: Partial<GridCanvasCustomEdge> = {},
): GridCanvasCustomEdge {
  return {
    id,
    source,
    sourceHandle: 'bottom',
    target,
    targetHandle: 'top',
    ...overrides,
  }
}

describe('network topology utilities', () => {
  it('reports unconnected buildings as topology warnings', () => {
    const diagnostics = getTopologyDiagnostics(
      [
        {
          id: 1,
          name: 'Library',
          connected_to_network: true,
        },
        {
          id: 2,
          name: 'Detached hall',
          connected_to_network: false,
        },
      ],
      [],
    )

    expect(diagnostics.warnings).toContainEqual({
      code: 'building_unconnected',
      nodeId: 'building-2',
      message: 'Detached hall is not connected to the network topology.',
      severity: 'warning',
    })
  })

  it('detects simple custom edge cycles before rendering topology links', () => {
    const diagnostics = getTopologyDiagnostics(
      [],
      [
        makeEdge('edge-a', 'building-1', 'mvBus'),
        makeEdge('edge-b', 'mvBus', 'building-1'),
      ],
    )

    expect(diagnostics.warnings).toContainEqual(
      expect.objectContaining({
        code: 'cycle_detected',
        severity: 'error',
      }),
    )
  })

  it('builds topology edge labels from custom connection metadata', () => {
    const labels = buildTopologyEdgeLabels([
      makeEdge('edge-a', 'gridSource', 'building-1', {
        distance_meters: 142.4,
        max_capacity_kw: 180,
        cable_type: 'underground',
      }),
    ])

    expect(labels).toEqual([
      {
        from: 'gridSource',
        to: 'building-1',
        cable_length_m: 142.4,
        cable_type: 'underground',
        capacity_kw: 180,
      },
    ])
  })

  it('filters topology to the selected LEC while preserving the grid path', () => {
    const tree = buildTopologyTree(
      [
        { id: 1, name: 'Library', zone_index: 0, connected_to_network: true, lec_id: 7 },
        { id: 2, name: 'Office', zone_index: 0, connected_to_network: true, lec_id: 8 },
      ],
      [],
      [],
    )

    const filtered = filterTopologyTree(tree, { lecId: 7 })

    expect(JSON.stringify(filtered)).toContain('building-1')
    expect(JSON.stringify(filtered)).not.toContain('building-2')
    expect(filtered.children[0]?.id).toBe('mvBus')
  })

  it('lays the tree out as buses and feeders that only run straight or step orthogonally', () => {
    const tree = buildTopologyTree(
      [
        { id: 1, name: 'A', zone_index: 0, connected_to_network: true },
        { id: 2, name: 'B', zone_index: 0, connected_to_network: true },
        { id: 3, name: 'C', zone_index: 1, connected_to_network: true },
      ],
      [],
      [],
      ['Residential', 'Industrial'],
    )
    const layout = layoutPowerDiagram(layoutTopologyTree(tree))
    const box = (id: string) => layout.boxes.find((b) => b.node.id === id)!

    expect(box('lvBus-0').node.label).toBe('Residential LV bus')
    expect(box('lvBus-0').kind).toBe('bar')
    expect(box('building-1').kind).toBe('card')

    // each bar reaches past the outermost feeder it carries
    for (const bar of layout.boxes.filter((b) => b.kind === 'bar')) {
      for (const child of bar.node.children) {
        expect(box(child.id).x).toBeGreaterThan(bar.left)
        expect(box(child.id).x).toBeLessThan(bar.left + bar.width)
      }
    }

    // every feeder moves along one axis at a time and joins its child at the child's own column
    for (const feeder of layout.feeders) {
      feeder.points.slice(1).forEach((point, index) => {
        const previous = feeder.points[index]
        expect(point.x === previous.x || point.y === previous.y).toBe(true)
      })
      const end = feeder.points[feeder.points.length - 1]
      const child = box(feeder.childId)
      expect(end.y).toBe(child.top)
      if (child.kind === 'card') expect(end.x).toBe(child.x)
    }

    // a bus feeds its buildings straight down: no sideways step
    const toBuilding = layout.feeders.find((f) => f.childId === 'building-2')!
    expect(toBuilding.points).toHaveLength(2)
    expect(toBuilding.taps).toEqual([toBuilding.points[0]])
  })

  it('labels a feeder with the cable drawn to the building behind its tap, either way round', () => {
    const tree = buildTopologyTree([{ id: 1, name: 'A', zone_index: 0, connected_to_network: true }], [], [])
    const layout = layoutPowerDiagram(layoutTopologyTree(tree))
    const cables = resolveFeederCables(
      buildTopologyEdgeLabels([
        makeEdge('e1', 'lvBus-0', 'tap-1', { distance_meters: 80, cable_type: 'underground' }),
        makeEdge('e2', 'tap-1', 'building-1'),
      ]),
      layout.feeders,
    )

    expect(cables.get('lvBus-0>building-1')).toMatchObject({ cable_length_m: 80, cable_type: 'underground' })
    expect(cables.size).toBe(1)
  })
})
