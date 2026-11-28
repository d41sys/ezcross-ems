import { describe, expect, it } from 'vitest'

import {
  CURRENT_GRID_CANVAS_LAYOUT_VERSION,
  extractGridCanvasState,
  extractStoredCanvasState,
  serializeGridCanvasState,
  type EnvironmentMetadata,
} from '@/lib/environment-metadata'

function makeEnvironment(metadata: EnvironmentMetadata | Record<string, unknown> | null) {
  return { metadata: metadata as EnvironmentMetadata | null }
}

describe('grid canvas metadata', () => {
  it('returns a stable default state when no grid canvas metadata exists', () => {
    const state = extractGridCanvasState(makeEnvironment(null))

    expect(state).toEqual({
      version: 1,
      layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
      buildingNodePositions: {},
      nodePositions: {},
      nodeSizes: {},
      customEdges: [],
      deletedEdgeIds: [],
      deletedNodeIds: [],
      expandedBuildingId: null,
      selectedTool: 'select',
      annotations: [],
    })
  })

  it('round-trips valid building positions and selected tool', () => {
    const state = extractGridCanvasState(
      makeEnvironment({
        grid_canvas_state: {
          version: 1,
          layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
          buildingNodePositions: {
            '12': { x: 480, y: 260 },
          },
          nodePositions: {
            gridSource: { x: 60, y: 80 },
            'transformer-1': { x: 240, y: 220 },
          },
          nodeSizes: {
            mvBus: { width: 720 },
          },
          customEdges: [
            {
              id: 'custom-mvBus-bottom-center-transformer-1-top',
              source: 'mvBus',
              sourceHandle: 'bottom-center',
              target: 'transformer-1',
              targetHandle: 'top',
            },
          ],
          expandedBuildingId: 12,
          selectedTool: 'text',
          annotations: [
            {
              id: 'note-1',
              type: 'text',
              position: { x: 120, y: 90 },
              text: 'Check feeder loading',
            },
          ],
        },
      }),
    )

    expect(serializeGridCanvasState(state)).toEqual({
      version: 1,
      layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
      buildingNodePositions: {
        '12': { x: 480, y: 260 },
      },
      nodePositions: {
        gridSource: { x: 60, y: 80 },
        'transformer-1': { x: 240, y: 220 },
      },
      nodeSizes: {
        mvBus: { width: 720 },
      },
      customEdges: [
        {
          id: 'custom-mvBus-bottom-center-transformer-1-top',
          source: 'mvBus',
          sourceHandle: 'bottom-center',
          target: 'transformer-1',
          targetHandle: 'top',
        },
      ],
      deletedEdgeIds: [],
      deletedNodeIds: [],
      expandedBuildingId: 12,
      selectedTool: 'text',
      annotations: [
        {
          id: 'note-1',
          type: 'text',
          position: { x: 120, y: 90 },
          text: 'Check feeder loading',
        },
      ],
    })
  })

  it('ignores malformed positions and annotations', () => {
    const state = extractGridCanvasState(
      makeEnvironment({
        grid_canvas_state: {
          version: 1,
          layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
          buildingNodePositions: {
            valid: { x: 10, y: 20 },
            missingY: { x: 10 },
            invalidX: { x: '10', y: 20 },
          },
          nodePositions: {
            gridSource: { x: 30, y: 40 },
            bad: { x: 30 },
          },
          nodeSizes: {
            mvBus: { width: 720 },
            invalid: { width: '720' },
          },
          customEdges: [
            {
              id: 'valid-edge',
              source: 'mvBus',
              sourceHandle: 'bottom-center',
              target: 'transformer-1',
              targetHandle: 'top',
            },
            {
              id: 'bad-edge',
              source: 'mvBus',
              target: 'transformer-1',
            },
          ],
          expandedBuildingId: '12',
          selectedTool: 'freehand',
          annotations: [
            { id: 'ok-highlight', type: 'highlight', position: { x: 1, y: 2 }, size: { width: 80, height: 40 } },
            { id: 'bad-highlight', type: 'highlight', position: { x: 1, y: 2 }, size: { width: '80', height: 40 } },
            { id: 'bad-text', type: 'text', position: { x: 1, y: 2 }, text: 42 },
            { id: 'bad-type', type: 'shape', position: { x: 1, y: 2 } },
          ],
        },
      }),
    )

    expect(state.buildingNodePositions).toEqual({ valid: { x: 10, y: 20 } })
    expect(state.nodePositions).toEqual({ gridSource: { x: 30, y: 40 } })
    expect(state.nodeSizes).toEqual({ mvBus: { width: 720 } })
    expect(state.customEdges).toEqual([
      {
        id: 'valid-edge',
        source: 'mvBus',
        sourceHandle: 'bottom-center',
        target: 'transformer-1',
        targetHandle: 'top',
      },
    ])
    expect(state.expandedBuildingId).toBeNull()
    expect(state.selectedTool).toBe('select')
    expect(state.annotations).toEqual([
      {
        id: 'ok-highlight',
        type: 'highlight',
        position: { x: 1, y: 2 },
        size: { width: 80, height: 40 },
      },
    ])
  })

  it('drops saved building positions from older generated layouts', () => {
    const state = extractGridCanvasState(
      makeEnvironment({
        grid_canvas_state: {
          version: 1,
          layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION - 1,
          buildingNodePositions: {
            '12': { x: 480, y: 260 },
          },
          nodePositions: {
            gridSource: { x: 60, y: 80 },
          },
          nodeSizes: {
            mvBus: { width: 720 },
          },
          customEdges: [
            {
              id: 'custom-mvBus-bottom-center-transformer-1-top',
              source: 'mvBus',
              sourceHandle: 'bottom-center',
              target: 'transformer-1',
              targetHandle: 'top',
            },
          ],
          expandedBuildingId: 12,
          selectedTool: 'select',
          annotations: [],
        },
      }),
    )

    expect(state.buildingNodePositions).toEqual({})
    expect(state.nodePositions).toEqual({})
    expect(state.nodeSizes).toEqual({})
    expect(state.customEdges).toEqual([])
    expect(state.layoutVersion).toBe(CURRENT_GRID_CANVAS_LAYOUT_VERSION)
  })

  it('preserves legacy canvas_state extraction while grid canvas is introduced', () => {
    const legacyState = extractStoredCanvasState(
      makeEnvironment({
        canvas_state: {
          hasPv: true,
          hasBess: false,
          hasHeatPump: false,
          hasBoiler: true,
          nodeStates: {},
          nodePositions: { pv: { x: 12, y: 34 } },
        },
      }),
    )

    expect(legacyState).toMatchObject({
      hasPv: true,
      hasBoiler: true,
      nodePositions: { pv: { x: 12, y: 34 } },
    })
  })
})
