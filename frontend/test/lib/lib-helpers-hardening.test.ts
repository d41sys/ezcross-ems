import { describe, expect, it } from 'vitest'

import type { EnvironmentRun } from '@/lib/api'
import {
  EDITOR_FIELD_NUMERIC_CLASS,
  getEditorSidePanelClass,
} from '@/lib/environment-editor-layout'
import {
  CURRENT_GRID_CANVAS_LAYOUT_VERSION,
  extractGridCanvasState,
  extractStoredBuildingInfo,
  extractStoredCanvasState,
  extractStoredRunConfig,
  extractStoredSimulationRows,
  extractStoredVisualizationRunState,
  serializeGridCanvasState,
  serializeSimulationRows,
  type EnvironmentMetadata,
  type GridCanvasCustomEdge,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import {
  createSelection,
  paramsToSelection,
  selectionToParams,
  updateSelection,
} from '@/lib/explanation-selection'
import {
  DIAGRAM,
  buildTopologyEdgeLabels,
  buildTopologyTree,
  filterTopologyTree,
  getTopologyDiagnostics,
  layoutPowerDiagram,
  layoutTopologyTree,
  resolveFeederCables,
  type FlatTopologyNode,
  type TopologyNode,
} from '@/lib/network-topology'
import {
  COLLAPSED_PANEL_VISIBLE_ROWS,
  MODAL_PANEL_SHELL_CLASS,
  PANEL_BOTTOM_FADE_CLASS,
  PANEL_FIELD_CLASS,
  PANEL_GROUP_CLASS,
  PANEL_GROUP_INNER_CLASS,
  PANEL_GROUP_TITLE_CLASS,
  PANEL_LABEL_CLASS,
  PANEL_MORE_BUTTON_CLASS,
  SIDE_PANEL_SHELL_CLASS,
} from '@/lib/panel-disclosure'
import {
  buildSimulationRowRunIndex,
  getComparableRunEntries,
  getLatestCompletedRunForRow,
  getLatestRowStatus,
} from '@/lib/simulation-runs'
import {
  buildVisualizationChartOption,
  type VisualizationSeriesSpec,
} from '@/lib/visualization-chart-options'
import type { ExplanationMode, ExplanationSelection } from '@/types/explanation-artifact'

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

function makeRun(overrides: Partial<EnvironmentRun> = {}): EnvironmentRun {
  return {
    id: 1,
    environment_id: 10,
    status: 'COMPLETED',
    algorithm: 'TROEF Building Model',
    selected_simulation_ids: ['row-1'],
    input_metadata_snapshot: {},
    result_summary: {
      'row-1': {
        kpis: { sc: 0.7, ss: 0.6, bess: 0.3, fp: 1.0, cap: 12, cost: 400 },
        series: {
          demand: [1, 2],
          pv: [3, 4],
          grid_import: [1, 1],
          grid_export: [0, 0],
          battery_charge: [0.5, 0.5],
          battery_discharge: [0, 0],
          soc: [50, 55],
          net_load: [1, 1],
        },
        hidden_fields: {},
      },
    },
    error_message: null,
    celery_task_id: null,
    started_at: '2026-04-17T10:00:00Z',
    completed_at: '2026-04-17T10:10:00Z',
    created_at: '2026-04-17T10:00:00Z',
    updated_at: '2026-04-17T10:10:00Z',
    ...overrides,
  }
}

describe('network-topology hardening', () => {
  it('normalizes invalid zone indices, deduplicates building IDs, and ignores blank zone labels', () => {
    const tree = buildTopologyTree(
      [
        { id: 1, name: 'Valid A', zone_index: Number.NaN, connected_to_network: true, lec_id: Number.NaN },
        { id: 1, name: 'Duplicate A', zone_index: 2, connected_to_network: true },
        { id: 2, name: 'Negative Zone', zone_index: -3, connected_to_network: true, lec_id: Number.POSITIVE_INFINITY },
        { id: 3, name: 'Float Zone', zone_index: 1.9, connected_to_network: true, lec_id: 4 },
        { id: Number.NaN, name: 'Bad ID', zone_index: 0, connected_to_network: true },
      ],
      [],
      [],
      ['   ', '  Commercial  '],
    )

    const transformers = tree.children[0].children
    expect(transformers.map((node) => node.id)).toEqual(['transformer-0', 'transformer-1'])
    expect(transformers[0].label).toBe('Transformer 1')
    expect(transformers[0].children[0].label).toBe('LV bus 1')
    expect(transformers[0].children[0].children.map((node) => node.id)).toEqual(['building-1', 'building-2'])
    expect(transformers[0].children[0].children[0].metadata.lec_id).toBeNull()
    expect(transformers[0].children[0].children[1].metadata.lec_id).toBeNull()

    expect(transformers[1].label).toBe('Commercial Transformer')
    expect(transformers[1].children[0].label).toBe('Commercial LV bus')
    expect(transformers[1].children[0].children.map((node) => node.id)).toEqual(['building-3'])
  })

  it('drops malformed edges and non-finite/negative edge metrics in buildTopologyEdgeLabels', () => {
    const labels = buildTopologyEdgeLabels([
      makeEdge('e1', 'gridSource', 'building-1', {
        distance_meters: Number.NaN,
        max_capacity_kw: -50,
      }),
      makeEdge('e2', 'gridSource', 'building-2', {
        distance_meters: Number.POSITIVE_INFINITY,
        max_capacity_kw: 250,
      }),
      makeEdge('e3', '   ', 'building-3'),
      makeEdge('e4', 'gridSource', ''),
    ])

    expect(labels).toEqual([
      {
        from: 'gridSource',
        to: 'building-1',
        label: undefined,
        cable_length_m: undefined,
        cable_type: undefined,
        capacity_kw: undefined,
      },
      {
        from: 'gridSource',
        to: 'building-2',
        label: undefined,
        cable_length_m: undefined,
        cable_type: undefined,
        capacity_kw: 250,
      },
    ])
  })

  it('detects self-loops, handles duplicate edges & prototype IDs, and avoids stack overflow on deep graphs', () => {
    const selfLoop = getTopologyDiagnostics([], [makeEdge('self', '__proto__', '__proto__')])
    expect(selfLoop.warnings).toEqual([
      {
        code: 'cycle_detected',
        nodeId: '__proto__',
        message: 'Topology connection cycle detected: __proto__ -> __proto__.',
        severity: 'error',
      },
    ])

    const protoCycle = getTopologyDiagnostics(
      [],
      [
        makeEdge('p1', 'constructor', 'toString'),
        makeEdge('p2', 'toString', 'hasOwnProperty'),
        makeEdge('p3', 'hasOwnProperty', 'constructor'),
        // duplicate parallel edge
        makeEdge('p1-dup', 'constructor', 'toString'),
      ],
    )
    expect(protoCycle.warnings).toHaveLength(1)
    expect(protoCycle.warnings[0].code).toBe('cycle_detected')

    // Deep acyclic chain of 2,500 edges must not overflow the call stack
    const deepEdges: GridCanvasCustomEdge[] = Array.from({ length: 2500 }, (_, i) =>
      makeEdge(`edge-${i}`, `node-${i}`, `node-${i + 1}`),
    )
    const deepDiag = getTopologyDiagnostics([], deepEdges)
    expect(deepDiag.warnings).toEqual([])
  })

  it('breaks cycles safely in layoutTopologyTree and filterTopologyTree without stack overflow', () => {
    const child: TopologyNode = {
      id: 'lvBus-0',
      type: 'lv-bus',
      label: 'LV',
      children: [],
      metadata: { voltage_level: '0.4 kV' },
    }
    const root: TopologyNode = {
      id: 'mvBus',
      type: 'substation',
      label: 'MV',
      children: [child],
      metadata: { voltage_level: '10 kV' },
    }
    // Create both a back-edge cycle and a self-loop
    child.children.push(root, child)

    const flat = layoutTopologyTree(root)
    expect(flat.map((item) => item.node.id)).toEqual(['mvBus', 'lvBus-0'])
    expect(flat.every((item) => Number.isFinite(item.x) && Number.isFinite(item.y))).toBe(true)

    const filtered = filterTopologyTree(root, { lecId: Number.NaN })
    expect(filtered.id).toBe('mvBus')
    expect(filtered.children.map((node) => node.id)).toEqual(['lvBus-0'])
    expect(() => JSON.stringify(filtered)).not.toThrow()
  })

  it('returns an acyclic spanning copy from filterTopologyTree when no node matches on a cyclic graph', () => {
    const child: TopologyNode = {
      id: 'lvBus-0',
      type: 'lv-bus',
      label: 'LV',
      children: [],
      metadata: { voltage_level: '0.4 kV' },
    }
    const root: TopologyNode = {
      id: 'mvBus',
      type: 'substation',
      label: 'MV',
      children: [child],
      metadata: { voltage_level: '10 kV' },
    }
    child.children.push(root, child)
    root.children.push(root)

    // Filter matches nothing (no node has nodeType === 'transformer' or voltageLevel === '999 kV')
    const filtered = filterTopologyTree(root, { nodeType: 'transformer', voltageLevel: '999 kV' })
    expect(filtered).not.toBe(root)
    expect(filtered.id).toBe('mvBus')
    expect(filtered.children.map((node) => node.id)).toEqual(['lvBus-0'])
    expect(filtered.children[0].children).toEqual([])
    expect(() => JSON.stringify(filtered)).not.toThrow()
  })

  it('handles deep 20,000-node chains in filterTopologyTree without call stack overflow', () => {
    const depth = 20_000
    let current: TopologyNode = {
      id: `node-${depth - 1}`,
      type: 'building',
      label: 'Leaf building',
      children: [],
      metadata: { lec_id: 42, voltage_level: '0.4 kV' },
    }
    for (let i = depth - 2; i >= 0; i -= 1) {
      current = {
        id: `node-${i}`,
        type: 'lv-bus',
        label: `Bus ${i}`,
        children: [current],
        metadata: { voltage_level: '0.4 kV' },
      }
    }
    const root = current

    // Matching leaf filter walks entire 20,000-node chain iteratively
    const matched = filterTopologyTree(root, { nodeType: 'building', lecId: 42 })
    let count = 0
    let cursor: TopologyNode | undefined = matched
    let lastId = ''
    while (cursor) {
      count += 1
      lastId = cursor.id
      cursor = cursor.children[0]
    }
    expect(count).toBe(depth)
    expect(lastId).toBe(`node-${depth - 1}`)

    // Non-matching filter also builds spanning fallback iteratively without stack overflow
    const fallback = filterTopologyTree(root, { nodeType: 'transformer' })
    let fallbackCount = 0
    let fallbackCursor: TopologyNode | undefined = fallback
    while (fallbackCursor) {
      fallbackCount += 1
      fallbackCursor = fallbackCursor.children[0]
    }
    expect(fallbackCount).toBe(depth)
  })

  it('processes diamond DAGs in linear time in filterTopologyTree without exponential blowup', () => {
    // 40-level diamond DAG has 2^40 (> 10^12) distinct root-to-leaf paths,
    // which would hang exponential path-based traversal but finishes linearly over a spanning view.
    const levels = 40
    let next: TopologyNode = {
      id: 'leaf-building',
      type: 'building',
      label: 'Target',
      children: [],
      metadata: { lec_id: 9, voltage_level: '0.4 kV' },
    }

    for (let i = levels - 1; i >= 0; i -= 1) {
      const left: TopologyNode = {
        id: `left-${i}`,
        type: 'lv-bus',
        label: `Left ${i}`,
        children: [next],
        metadata: { voltage_level: '0.4 kV' },
      }
      const right: TopologyNode = {
        id: `right-${i}`,
        type: 'lv-bus',
        label: `Right ${i}`,
        children: [next],
        metadata: { voltage_level: '0.4 kV' },
      }
      next = {
        id: `join-${i}`,
        type: 'substation',
        label: `Join ${i}`,
        children: [left, right],
        metadata: { voltage_level: '10 kV' },
      }
    }

    const matched = filterTopologyTree(next, { nodeType: 'building', lecId: 9 })
    expect(matched.id).toBe('join-0')
    expect(JSON.stringify(matched)).toContain('leaf-building')

    const unmatched = filterTopologyTree(next, { nodeType: 'transformer' })
    expect(unmatched.id).toBe('join-0')
    expect(() => JSON.stringify(unmatched)).not.toThrow()
  })

  it('returns finite zero bounds for empty layouts and handles sparse/NaN depths and card heights', () => {
    const empty = layoutPowerDiagram([])
    expect(empty).toEqual({
      boxes: [],
      feeders: [],
      bounds: { left: 0, top: 0, right: 0, bottom: 0 },
    })

    const building: TopologyNode = {
      id: 'building-1',
      type: 'building',
      label: 'Hall',
      children: [],
      metadata: {},
    }
    const bus: TopologyNode = {
      id: 'lvBus-0',
      type: 'lv-bus',
      label: 'LV Bus',
      children: [building],
      metadata: {},
    }
    const malformedFlat: FlatTopologyNode[] = [
      { node: bus, depth: 2, x: Number.NaN, y: 0, parentId: 'lvBus-0' },
      { node: building, depth: 5, x: 100, y: 0, parentId: 'lvBus-0' },
    ]

    const layout = layoutPowerDiagram(malformedFlat, () => Number.NaN)
    expect(layout.boxes).toHaveLength(2)
    expect(layout.feeders).toHaveLength(1)
    expect(layout.boxes.find((b) => b.node.id === 'building-1')?.height).toBe(DIAGRAM.cardHeight)
    for (const value of Object.values(layout.bounds)) {
      expect(Number.isFinite(value)).toBe(true)
    }
    for (const box of layout.boxes) {
      expect(Number.isFinite(box.left)).toBe(true)
      expect(Number.isFinite(box.top)).toBe(true)
      expect(Number.isFinite(box.width)).toBe(true)
      expect(Number.isFinite(box.height)).toBe(true)
    }
  })

  it('handles prototype keys and malformed tap IDs in resolveFeederCables', () => {
    const resolved = resolveFeederCables(
      [
        { from: '__proto__', to: 'constructor', cable_length_m: 42 },
        { from: 'tap-', to: 'lvBus-0', cable_length_m: 10 },
        { from: '  ', to: 'building-1' },
      ],
      [
        {
          id: '__proto__>constructor',
          parentId: '__proto__',
          childId: 'constructor',
          points: [],
          taps: [],
          labelAt: { x: 0, y: 0 },
        },
      ],
    )

    expect(resolved.get('__proto__>constructor')?.cable_length_m).toBe(42)
    expect(resolved.size).toBe(1)
  })
})

describe('panel-disclosure hardening', () => {
  it('exports valid SSR-safe disclosure tokens and positive collapsed row count', () => {
    expect(Number.isInteger(COLLAPSED_PANEL_VISIBLE_ROWS)).toBe(true)
    expect(COLLAPSED_PANEL_VISIBLE_ROWS).toBeGreaterThan(0)

    const tokens = [
      MODAL_PANEL_SHELL_CLASS,
      SIDE_PANEL_SHELL_CLASS,
      PANEL_BOTTOM_FADE_CLASS,
      PANEL_MORE_BUTTON_CLASS,
      PANEL_LABEL_CLASS,
      PANEL_FIELD_CLASS,
      PANEL_GROUP_CLASS,
      PANEL_GROUP_INNER_CLASS,
      PANEL_GROUP_TITLE_CLASS,
    ]
    for (const token of tokens) {
      expect(typeof token).toBe('string')
      expect(token.trim().length).toBeGreaterThan(0)
    }
  })
})

describe('simulation-runs hardening', () => {
  it('prevents prototype-key crashes for toString, constructor, __proto__, and hasOwnProperty row IDs', () => {
    const protoIds = ['toString', 'constructor', '__proto__', 'hasOwnProperty']

    // Empty runs must never crash by indexing Object.prototype methods
    for (const id of protoIds) {
      expect(getLatestCompletedRunForRow([], id)).toBeNull()
      expect(getLatestRowStatus([], id)).toBe('Draft')
      expect(getComparableRunEntries([], id)).toEqual([])
    }

    const runs: EnvironmentRun[] = [
      makeRun({
        id: 50,
        selected_simulation_ids: protoIds,
        result_summary: {
          by_simulation_id: {
            constructor: { SC: 0.8, SS: 0.5, BESS: 0.2, FP: 1.1, Cap: 10, Cost: 300, row_id: 'constructor' },
          },
        },
      }),
    ]

    const index = buildSimulationRowRunIndex(runs)
    expect(Object.prototype.hasOwnProperty.call(index, '__proto__')).toBe(true)
    expect(Object.getPrototypeOf(index)).toBe(Object.prototype)
    expect(index.toString).toHaveLength(1)
    expect(getLatestCompletedRunForRow(runs, 'constructor')?.kpis?.SC).toBe(0.8)
    // toString has no own entry in by_simulation_id and must NOT read Object.prototype.toString
    expect(getLatestCompletedRunForRow(runs, 'toString')).toBeNull()
    expect(getLatestRowStatus(runs, 'toString')).toBe('Completed')
  })

  it('orders valid timestamps newest-first even with malformed dates and never mutates input arrays', () => {
    const runs: EnvironmentRun[] = [
      makeRun({ id: 1, created_at: 'not-a-date' }),
      makeRun({ id: 2, created_at: '2026-04-17T08:00:00Z' }),
      makeRun({ id: 3, created_at: '' }),
      makeRun({ id: 4, created_at: '2026-04-17T12:00:00Z' }),
      makeRun({ id: 5, created_at: '2026-04-17T12:00:00Z' }),
    ]
    const originalOrder = runs.map((r) => r.id)

    const index = buildSimulationRowRunIndex(runs)

    expect(runs.map((r) => r.id)).toEqual(originalOrder)
    // Valid timestamps descending (tie-broken by id desc), invalid timestamps last (tie-broken by id desc)
    expect(index['row-1'].map((entry) => entry.runId)).toEqual([5, 4, 2, 3, 1])
  })

  it('normalizes case-variant statuses, rejects non-finite KPIs, and deduplicates row IDs per run', () => {
    const runs: EnvironmentRun[] = [
      makeRun({
        id: 10,
        status: ' completed ' as EnvironmentRun['status'],
        selected_simulation_ids: ['row-1', 'row-1', '  '],
      }),
      makeRun({
        id: 11,
        status: 'queued' as EnvironmentRun['status'],
        selected_simulation_ids: ['row-q'],
        result_summary: null,
      }),
      makeRun({
        id: 12,
        status: 'Running' as EnvironmentRun['status'],
        selected_simulation_ids: ['row-r'],
        result_summary: null,
      }),
      makeRun({
        id: 13,
        status: 'COMPLETED',
        selected_simulation_ids: ['row-nan'],
        result_summary: {
          'row-nan': {
            kpis: { sc: Number.NaN, ss: 0.5, bess: 0.2, fp: 1, cap: 10, cost: Number.POSITIVE_INFINITY },
            series: {
              demand: [1],
              pv: [1],
              grid_import: [1],
              grid_export: [0],
              battery_charge: [0],
              battery_discharge: [0],
              soc: [50],
              net_load: [1],
            },
            hidden_fields: {},
          },
        },
      }),
    ]

    const index = buildSimulationRowRunIndex(runs)
    expect(index['row-1']).toHaveLength(1)
    expect(index['row-1'][0].latestStatus).toBe('Completed')
    expect(index['row-1'][0].comparable).toBe(true)

    expect(getLatestRowStatus(runs, 'row-q')).toBe('Queued')
    expect(getLatestRowStatus(runs, 'row-r')).toBe('Running')
    expect(getLatestCompletedRunForRow(runs, 'row-nan')).toBeNull()
    expect(getComparableRunEntries(runs, 'row-nan')).toEqual([])

    // Null/malformed runs input at runtime
    expect(buildSimulationRowRunIndex(null as unknown as EnvironmentRun[])).toEqual({})
  })
})

describe('visualization-chart-options hardening', () => {
  it('sanitizes NaN and +/-Infinity in scalar and tuple series data and computes finite axes on empty labels', () => {
    const tupleSeries: VisualizationSeriesSpec[] = [
      {
        id: 'pv',
        name: 'PV',
        data: [
          [0, 10],
          [Number.NaN, 20],
          [2, Number.POSITIVE_INFINITY],
          [4, Number.NEGATIVE_INFINITY],
          [Number.POSITIVE_INFINITY, 30],
        ],
        color: '#3b82f6',
        yAxisIndex: 0,
      },
    ]

    const option = buildVisualizationChartOption({
      labels: [],
      series: tupleSeries,
    })

    const chartSeries = Array.isArray(option.series) ? option.series : []
    expect(chartSeries[0]).toMatchObject({
      data: [
        [0, 10],
        [2, null],
        [4, null],
      ],
    })
    expect(option.xAxis).toMatchObject({
      type: 'value',
      min: 0,
      max: 4,
    })

    const scalarOption = buildVisualizationChartOption({
      labels: ['a', 'b', 'c', 'd'],
      series: [
        {
          name: 'Load',
          data: [1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY],
          color: '#111',
          yAxisIndex: 0,
        },
      ],
    })
    const scalarSeries = Array.isArray(scalarOption.series) ? scalarOption.series : []
    expect(scalarSeries[0]).toMatchObject({
      data: [1, null, null, null],
    })
  })

  it('escapes/strips HTML tags and ECharts rich-text delimiters from axis units', () => {
    const option = buildVisualizationChartOption({
      labels: ['00:00'],
      series: [
        {
          name: 'Injected Power',
          data: [12],
          color: '#000',
          unit: '<img src=x onerror=alert(1)>',
          yAxisIndex: 0,
        },
        {
          name: 'Rich Text State',
          data: [50],
          color: '#000',
          unit: '{danger|EUR/kWh}\n',
          yAxisIndex: 1,
        },
      ],
    })

    const yAxes = Array.isArray(option.yAxis) ? option.yAxis : []
    expect(yAxes[0]).toMatchObject({
      axisLabel: { formatter: '{value} kW' },
    })
    expect(yAxes[1]).toMatchObject({
      axisLabel: { formatter: '{value} dangerEUR/kWh' },
    })
  })

  it('normalizes inverted/non-finite zoomWindow, clamps visual props, and resists prototype selected keys', () => {
    const option = buildVisualizationChartOption({
      labels: ['00:00', '01:00'],
      series: [
        {
          id: 'toString',
          name: 'toString',
          data: [5, 10],
          color: '#111',
          yAxisIndex: 0,
          lineWidth: Number.NaN,
          areaOpacity: 2.5,
        },
        {
          id: 'pv-2',
          name: 'PV 2',
          data: [8, 9],
          color: '#222',
          yAxisIndex: 0,
        },
      ],
      selected: { toString: false },
      zoomWindow: { start: 85, end: 15 },
      showDataZoom: true,
      gridRight: Number.NEGATIVE_INFINITY,
    })

    const dataZoom = Array.isArray(option.dataZoom) ? option.dataZoom : []
    expect(dataZoom[0]).toMatchObject({ start: 15, end: 85 })
    expect(dataZoom[1]).toMatchObject({ start: 15, end: 85 })
    expect(option.grid).toMatchObject({ right: 48 })

    const chartSeries = Array.isArray(option.series) ? option.series : []
    expect(chartSeries[0]).toMatchObject({
      data: [null, null],
      lineStyle: { width: 1.5 },
      areaStyle: { opacity: 1 },
    })
    expect(chartSeries[0]).not.toHaveProperty('markLine')
    // Zero line shifts to the first selected power series
    expect(chartSeries[1]).toHaveProperty('markLine')
  })

  it('handles non-finite zoom bounds and prototype lookup when selected is empty', () => {
    const option = buildVisualizationChartOption({
      labels: ['00:00'],
      series: [
        {
          name: 'constructor',
          data: [3],
          color: '#333',
          yAxisIndex: 0,
        },
      ],
      selected: {},
      zoomWindow: { start: Number.NaN, end: Number.POSITIVE_INFINITY },
      showDataZoom: true,
    })

    const dataZoom = Array.isArray(option.dataZoom) ? option.dataZoom : []
    expect(dataZoom[0]).toMatchObject({ start: 0, end: 100 })
    const chartSeries = Array.isArray(option.series) ? option.series : []
    expect(chartSeries[0]).toMatchObject({ data: [3] })
  })
})

describe('explanation-selection hardening', () => {
  it('sanitizes malformed URL params including NaN/zero/negative versions, invalid modes, and blank fields', () => {
    const malformed = new URLSearchParams(
      'artifact=not-a-number&mode=admin&scope=%20%20&start=&end=%20&comparison=&cohort=',
    )
    expect(paramsToSelection(malformed)).toEqual({
      artifactVersion: 1,
      scope: 'global',
      target: '',
      start: null,
      end: null,
      comparison: null,
      cohort: null,
      mode: 'guided',
    })

    expect(paramsToSelection(new URLSearchParams('artifact=0')).artifactVersion).toBe(1)
    expect(paramsToSelection(new URLSearchParams('artifact=-4')).artifactVersion).toBe(1)
    expect(paramsToSelection(new URLSearchParams('artifact=1.5')).artifactVersion).toBe(1)
    expect(paramsToSelection(new URLSearchParams('artifact=Infinity')).artifactVersion).toBe(1)
    expect(paramsToSelection(new URLSearchParams('artifact=')).artifactVersion).toBe(1)
    expect(paramsToSelection(new URLSearchParams('artifact=3&mode=expert'))).toMatchObject({
      artifactVersion: 3,
      mode: 'expert',
    })
    expect(paramsToSelection(null as unknown as URLSearchParams)).toEqual(createSelection())
  })

  it('preserves invariants in createSelection, updateSelection, and selectionToParams', () => {
    const created = createSelection({
      artifactVersion: Number.NaN,
      mode: 'bogus' as ExplanationMode,
      scope: '   ',
      start: '',
    })
    expect(created).toEqual({
      artifactVersion: 1,
      scope: 'global',
      target: '',
      start: null,
      end: null,
      comparison: null,
      cohort: null,
      mode: 'guided',
    })

    const valid = createSelection({ artifactVersion: 2, mode: 'expert', scope: 'drivers', cohort: 'weekend' })
    const updated = updateSelection(valid, {
      artifactVersion: -1,
      mode: undefined,
      scope: '',
      cohort: '',
    })
    expect(updated).toEqual({
      artifactVersion: 2,
      scope: 'drivers',
      target: '',
      start: null,
      end: null,
      comparison: null,
      cohort: null,
      mode: 'expert',
    })
    expect(valid.cohort).toBe('weekend')

    const params = selectionToParams({
      ...valid,
      artifactVersion: Number.POSITIVE_INFINITY,
      mode: 'invalid' as ExplanationMode,
      scope: '  ',
    } as ExplanationSelection)
    expect(params.get('artifact')).toBe('1')
    expect(params.get('mode')).toBe('guided')
    expect(params.get('scope')).toBeNull()
  })
})

describe('environment-metadata hardening', () => {
  it('rejects non-finite/negative coordinates, sizes, scales, zooms, and prototype keys in grid canvas state', () => {
    const rawPositions = JSON.parse(
      '{"__proto__":{"x":1,"y":2},"constructor":{"x":3,"y":4},"valid":{"x":10,"y":20}}',
    ) as Record<string, unknown>

    const state = extractGridCanvasState({
      metadata: {
        grid_canvas_state: {
          version: 2,
          layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
          buildingNodePositions: {
            ...rawPositions,
            nanPos: { x: Number.NaN, y: 10 },
            infPos: { x: 10, y: Number.POSITIVE_INFINITY },
          },
          nodePositions: rawPositions,
          nodeSizes: {
            __proto__: { width: 100 },
            zero: { width: 0 },
            negative: { width: -50 },
            nanHeight: { width: 200, height: Number.NaN },
            negHeight: { width: 200, height: -20 },
            ok: { width: 320, height: 140 },
          },
          customEdges: [
            {
              id: 'e1',
              source: 'mvBus',
              sourceHandle: 'bottom',
              target: 'b1',
              targetHandle: 'top',
              distance_meters: Number.NaN,
              voltage_level: -10,
              max_capacity_kw: Number.POSITIVE_INFINITY,
              waypoints: [
                { x: 10, y: 20 },
                { x: Number.NaN, y: 5 },
              ],
            },
            {
              id: '   ',
              source: 'mvBus',
              sourceHandle: 'bottom',
              target: 'b1',
              targetHandle: 'top',
            },
          ],
          deletedEdgeIds: ['e0', '   ', 123],
          deletedNodeIds: ['n0', ''],
          expandedBuildingId: Number.NaN,
          selectedTool: 'arrow',
          annotations: [
            { id: 'h1', type: 'highlight', position: { x: 0, y: 0 }, size: { width: 0, height: 10 } },
            { id: 'h2', type: 'highlight', position: { x: 0, y: 0 }, size: { width: 50, height: Number.POSITIVE_INFINITY } },
            { id: 'a1', type: 'arrow', source: '  ', target: 'b1' },
            { id: 't1', type: 'text', position: { x: 5, y: 6 }, text: 'hello' },
          ],
          grid_scale_meters: 0,
          viewport: { zoom: -1, center: { x: 0, y: 0 } },
        },
      } as unknown as EnvironmentMetadata,
    })

    expect(state.buildingNodePositions).toEqual({ valid: { x: 10, y: 20 } })
    expect(Object.prototype.hasOwnProperty.call(state.buildingNodePositions, '__proto__')).toBe(false)
    expect(state.nodeSizes).toEqual({
      nanHeight: { width: 200 },
      negHeight: { width: 200 },
      ok: { width: 320, height: 140 },
    })
    expect(state.customEdges).toEqual([
      {
        id: 'e1',
        source: 'mvBus',
        sourceHandle: 'bottom',
        target: 'b1',
        targetHandle: 'top',
        waypoints: [{ x: 10, y: 20 }],
      },
    ])
    expect(state.deletedEdgeIds).toEqual(['e0'])
    expect(state.deletedNodeIds).toEqual(['n0'])
    expect(state.expandedBuildingId).toBeNull()
    expect(state.annotations).toEqual([{ id: 't1', type: 'text', position: { x: 5, y: 6 }, text: 'hello' }])
    expect(state.grid_scale_meters).toBeUndefined()
    expect(state.viewport).toBeUndefined()
  })

  it('deep-clones nested structures in serializeGridCanvasState and validates legacy canvas_state', () => {
    const input: GridCanvasState = {
      version: 2,
      layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
      buildingNodePositions: { '1': { x: 10, y: 20 } },
      nodePositions: { mvBus: { x: 30, y: 40 } },
      nodeSizes: { mvBus: { width: 500, height: 40 } },
      customEdges: [
        {
          id: 'e1',
          source: 'mvBus',
          sourceHandle: 'bottom',
          target: 'building-1',
          targetHandle: 'top',
          waypoints: [{ x: 1, y: 2 }],
        },
      ],
      deletedEdgeIds: ['old'],
      deletedNodeIds: ['gone'],
      expandedBuildingId: 1,
      selectedTool: 'select',
      annotations: [
        { id: 'h1', type: 'highlight', position: { x: 5, y: 6 }, size: { width: 80, height: 40 } },
      ],
      grid_scale_meters: 10,
      viewport: { zoom: 1.5, center: { x: 100, y: 200 } },
    }

    const serialized = serializeGridCanvasState(input)
    serialized.buildingNodePositions['1'].x = 999
    serialized.nodeSizes.mvBus.width = 999
    serialized.customEdges[0].waypoints![0].x = 999
    if (serialized.annotations[0].type === 'highlight') {
      serialized.annotations[0].position.x = 999
      serialized.annotations[0].size.width = 999
    }
    serialized.viewport!.center.x = 999

    expect(input.buildingNodePositions['1'].x).toBe(10)
    expect(input.nodeSizes.mvBus.width).toBe(500)
    expect(input.customEdges[0].waypoints![0].x).toBe(1)
    expect(input.annotations[0].type === 'highlight' && input.annotations[0].position.x).toBe(5)
    expect(input.annotations[0].type === 'highlight' && input.annotations[0].size.width).toBe(80)
    expect(input.viewport!.center.x).toBe(100)

    const legacy = extractStoredCanvasState({
      metadata: {
        canvas_state: {
          hasPv: true,
          nodeStates: JSON.parse('{"__proto__":{"enabled":true},"pv":{"enabled":true}}'),
          nodePositions: {
            pv: { x: 10, y: 20 },
            bad: { x: Number.NaN, y: 20 },
          },
        },
      } as unknown as EnvironmentMetadata,
    })
    expect(legacy?.nodePositions).toEqual({ pv: { x: 10, y: 20 } })
    expect(Object.prototype.hasOwnProperty.call(legacy?.nodeStates ?? {}, '__proto__')).toBe(false)
  })

  it('sanitizes simulation rows, run config, and building info against whitespace and prototype keys', () => {
    const rawRow = JSON.parse('{"__proto__":{"polluted":true},"id":"   ","description":"Case A"}') as Record<
      string,
      unknown
    >
    const rows = extractStoredSimulationRows({
      metadata: {
        simulation_rows: [rawRow, null, 'invalid'],
      } as unknown as EnvironmentMetadata,
    })

    expect(rows).toHaveLength(1)
    expect(rows[0].id).toBe('1')
    expect(Object.prototype.hasOwnProperty.call(rows[0], '__proto__')).toBe(false)
    expect(serializeSimulationRows(null as unknown as typeof rows)).toEqual([])

    const runState = extractStoredVisualizationRunState({
      metadata: {
        visualization_run: {
          algorithm: '   ',
          selectedKpis: ['SC', '  ', 42],
          selectedIds: ['row-1', ''],
          jobId: '   ',
        },
      } as unknown as EnvironmentMetadata,
    })
    expect(runState).toEqual({
      algorithm: 'TROEF Building Model',
      selectedKpis: ['SC'],
      selectedIds: ['row-1'],
      jobId: undefined,
    })
    expect(extractStoredRunConfig(null)).toEqual({
      algorithm: 'TROEF Building Model',
      selectedKpis: ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'],
    })

    const buildingInfo = extractStoredBuildingInfo(
      null as unknown as { metadata: EnvironmentMetadata | null; name: string },
      'group-1',
    )
    expect(buildingInfo.name).toBe('')
    expect(buildingInfo.groupBuildingId).toBe('group-1')
  })
})

describe('environment-editor-layout hardening', () => {
  it('produces deterministic classes and handles omitted or undefined options safely', () => {
    const collapsed = getEditorSidePanelClass({ expanded: false })
    const expanded = getEditorSidePanelClass({ expanded: true })

    expect(getEditorSidePanelClass()).toBe(collapsed)
    expect(getEditorSidePanelClass({})).toBe(collapsed)
    expect(getEditorSidePanelClass(undefined as unknown as { expanded: boolean })).toBe(collapsed)
    expect(getEditorSidePanelClass(null as unknown as { expanded: boolean })).toBe(collapsed)
    expect(expanded).not.toBe(collapsed)
    expect(expanded).toContain('[max-block-size:min(72svh,var(--editor-panel-expanded-block-size))]')
    expect(collapsed).toContain('h-auto')
    expect(EDITOR_FIELD_NUMERIC_CLASS).toContain('tabular-nums')
  })
})
