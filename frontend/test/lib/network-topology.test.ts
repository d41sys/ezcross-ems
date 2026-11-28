import { describe, expect, it } from 'vitest'

import {
  buildTopologyEdgeLabels,
  buildTopologyTree,
  filterTopologyTree,
  getTopologyDiagnostics,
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
})
