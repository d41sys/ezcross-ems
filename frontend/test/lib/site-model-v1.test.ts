import { describe, expect, it } from 'vitest'

import {
  ASSET_TYPES,
  ASSET_TYPE_SPECS,
  CONNECTION_TYPES,
  CONNECTION_TYPE_SPECS,
  GRID_CANVAS_STATE_V3_LAYOUT_VERSION,
  SITE_MODEL_SCHEMA_VERSION,
  VIEW_LAYOUTS_SCHEMA_VERSION,
  canonicalJson,
  computeSiteModelFingerprint,
  createSiteModel,
  createViewLayouts,
  fromGridCanvasStateV3,
  toGridCanvasStateV3,
  updateViewLayout,
  validateSiteModel,
  validateViewLayouts,
  type GridCanvasStateV3Input,
  type SiteModelInput,
} from '@/lib/site-model-v1'

const GOLDEN_BEFO_FINGERPRINT =
  '22e779630ebd22182d52839e3339a36f47d615083116024be05fbbbdc8e7a36d'

function makeBefoSiteInput(): SiteModelInput {
  return {
    site_id: 'site-befo-almelo',
    name: 'Befo Factory Almelo',
    country: 'NL',
    grid_import_limit_kw: 250,
    grid_export_limit_kw: 0,
    assets: [
      {
        id: 'grid-main',
        asset_type: 'GRID',
        name: 'Main Grid Connection',
        params: {
          import_limit_kw: 250,
          export_limit_kw: 0,
          voltage_kv: 10,
        },
      },
      {
        id: 'pv-roof',
        asset_type: 'SOLAR_PV',
        name: 'Factory Roof PV',
        params: {
          capacity_kwp: 168,
          tilt_deg: 15,
          azimuth_deg: 180,
          inverter_efficiency_pct: 97.5,
        },
      },
      {
        id: 'bess-1',
        asset_type: 'BATTERY',
        name: 'Planned BESS',
        params: {
          power_kw: 50,
          storage_kwh: 100,
          round_trip_efficiency_pct: 90,
          soc_min_pct: 10,
          soc_max_pct: 90,
        },
      },
    ],
    connections: [],
  }
}

function makeFullV3State(): GridCanvasStateV3Input {
  return {
    version: 2,
    layoutVersion: 3,
    buildingNodePositions: {
      '12': { x: 480, y: 260 },
      '13': { x: 820.5, y: 260 },
    },
    nodePositions: {
      gridSource: { x: 60, y: 80 },
      mvBus: { x: 240, y: 140 },
      'transformer-1': { x: 240, y: 220 },
      'bess-1': { x: 520, y: 410 },
    },
    nodeSizes: {
      mvBus: { width: 720 },
      'building-12': { width: 320, height: 180 },
    },
    customEdges: [
      {
        id: 'edge-mv-tx1',
        source: 'mvBus',
        sourceHandle: 'bottom-center',
        target: 'transformer-1',
        targetHandle: 'top',
        distance_meters: 85,
        label: 'MV Feeder 1',
        cable_type: 'underground',
        voltage_level: 10,
        max_capacity_kw: 250,
        waypoints: [
          { x: 240, y: 180 },
          { x: 245, y: 200 },
        ],
      },
      {
        id: 'edge-heat-loop',
        source: 'hp-1',
        sourceHandle: 'out-heat',
        target: 'tes-1',
        targetHandle: 'in-heat',
        distance_meters: 22.5,
        label: 'DHW Loop',
        max_capacity_kw: 80,
        carrier: 'heat',
        vendor_tag: 'insulated-pex',
      } as unknown as GridCanvasStateV3Input['customEdges'] extends
        | Array<infer T>
        | undefined
        ? T
        : never,
      {
        id: 'edge-minimal',
        source: 'transformer-1',
        sourceHandle: 'bottom',
        target: 'bess-1',
        targetHandle: 'top',
      },
    ],
    deletedEdgeIds: ['e-legacy-1'],
    deletedNodeIds: ['n-legacy-2'],
    expandedBuildingId: 12,
    selectedTool: 'arrow',
    annotations: [
      {
        id: 'note-1',
        type: 'text',
        position: { x: 120, y: 90 },
        text: 'Zero-export congested feeder',
      },
      {
        id: 'zone-1',
        type: 'highlight',
        position: { x: 400, y: 200 },
        size: { width: 260, height: 140 },
        label: 'Industrial hall',
      },
      {
        id: 'zone-2',
        type: 'highlight',
        position: { x: 10, y: 20 },
        size: { width: 80, height: 40 },
      },
      {
        id: 'arrow-1',
        type: 'arrow',
        source: 'mvBus',
        target: 'bess-1',
        label: 'Flex dispatch',
      },
      {
        id: 'arrow-2',
        type: 'arrow',
        source: 'gridSource',
        target: 'mvBus',
      },
    ],
    grid_scale_meters: 25,
    dismissed_suggestions: ['suggest-pv-tilt', 'suggest-bess-cap'],
    viewport: {
      zoom: 1.25,
      center: { x: 360, y: 220 },
    },
    customTheme: 'dark-grid',
    snapGridPx: 16,
    experimentalMeta: { owner: 'tue-lab', flags: [true, false] },
  }
}

describe('site-model-v1', () => {
  it('defines complete asset and connection catalogs with explicit units and limits', () => {
    const expectedAssets = [
      'SOLAR_PV',
      'SOLAR_THERMAL',
      'BATTERY',
      'EV_CHARGER',
      'HEAT_PUMP',
      'THERMAL_STORAGE',
      'BOILER',
      'CHP',
      'P2X',
      'GRID',
      'BUILDING',
      'ELECTRICITY_DEMAND',
      'HEAT_DEMAND',
      'BUS',
    ]
    expect([...ASSET_TYPES]).toEqual(expectedAssets)
    expect(Object.keys(ASSET_TYPE_SPECS)).toEqual(expectedAssets)

    for (const assetType of ASSET_TYPES) {
      const spec = ASSET_TYPE_SPECS[assetType]
      expect(spec.type).toBe(assetType)
      expect(spec.label.length).toBeGreaterThan(0)
      expect(spec.carriers.length).toBeGreaterThan(0)
      expect(spec.fields.length).toBeGreaterThan(0)

      const seenKeys = new Set<string>()
      for (const field of spec.fields) {
        expect(seenKeys.has(field.key)).toBe(false)
        seenKeys.add(field.key)
        expect(field.unit.trim()).not.toBe('')
        expect(typeof field.required).toBe('boolean')
        if (field.value_type === 'number') {
          expect(field.min).not.toBeNull()
          expect(field.max).not.toBeNull()
          expect(Number.isFinite(field.min)).toBe(true)
          expect(Number.isFinite(field.max)).toBe(true)
          expect((field.min as number) <= (field.max as number)).toBe(true)
        } else {
          expect(field.value_type).toBe('boolean')
          expect(field.unit).toBe('bool')
          expect(field.min).toBeNull()
          expect(field.max).toBeNull()
        }
      }
    }

    const expectedConnections = [
      'ELECTRIC_AC',
      'ELECTRIC_DC',
      'THERMAL_HEAT',
      'THERMAL_COOLING',
      'FUEL_GAS',
      'HYDROGEN',
    ]
    expect([...CONNECTION_TYPES]).toEqual(expectedConnections)
    expect(Object.keys(CONNECTION_TYPE_SPECS)).toEqual(expectedConnections)

    for (const connType of CONNECTION_TYPES) {
      const spec = CONNECTION_TYPE_SPECS[connType]
      expect(spec.type).toBe(connType)
      expect(spec.label.length).toBeGreaterThan(0)
      const byKey = Object.fromEntries(spec.fields.map((f) => [f.key, f]))
      expect(byKey.rated_capacity_kw.unit).toBe('kW')
      expect(byKey.length_m.unit).toBe('m')
      expect(byKey.loss_pct.unit).toBe('%')
      expect(byKey.bidirectional.value_type).toBe('boolean')
      for (const field of spec.fields) {
        expect(field.unit.trim()).not.toBe('')
        if (field.value_type === 'number') {
          expect(field.min).not.toBeNull()
          expect(field.max).not.toBeNull()
          expect((field.min as number) <= (field.max as number)).toBe(true)
        }
      }
    }
  })

  it('guarantees layout mutations never alter siteModel or its SHA-256 fingerprint', () => {
    const doc = fromGridCanvasStateV3(makeBefoSiteInput(), makeFullV3State())
    const originalModel = structuredClone(doc.siteModel)
    const originalFingerprint = computeSiteModelFingerprint(originalModel)

    expect(originalFingerprint).toMatch(/^[0-9a-f]{64}$/)

    const afterSchematic = updateViewLayout(doc, 'schematic', (view) => ({
      ...view,
      nodePositions: {
        ...view.nodePositions,
        gridSource: { x: 999, y: -120.5 },
      },
      buildingNodePositions: {
        ...view.buildingNodePositions,
        '12': { x: 1500, y: 880 },
      },
      nodeSizes: {
        ...view.nodeSizes,
        mvBus: { width: 980, height: 42 },
      },
      edgeWaypoints: {
        ...view.edgeWaypoints,
        'edge-mv-tx1': [{ x: 100, y: 200 }],
      },
      annotations: [
        ...view.annotations,
        {
          id: 'note-moved',
          type: 'text',
          position: { x: 50, y: 50 },
          text: 'Repositioned on screen',
        },
      ],
      activeTool: 'text',
      viewport: { zoom: 2.5, center: { x: -40, y: 512 } },
    }))

    expect(afterSchematic.siteModel).toEqual(originalModel)
    expect(computeSiteModelFingerprint(afterSchematic.siteModel)).toBe(
      originalFingerprint,
    )
    expect(
      afterSchematic.layouts.views.schematic?.nodePositions.gridSource,
    ).toEqual({ x: 999, y: -120.5 })

    const afterMap = updateViewLayout(afterSchematic, 'map', (view) => ({
      ...view,
      nodeCoordinates: {
        'grid-main': { lat: 52.3567, lon: 6.6625 },
        'pv-roof': { lat: 52.3569, lon: 6.6628 },
      },
      edgeRoutes: {
        'edge-mv-tx1': [
          { lat: 52.3567, lon: 6.6625 },
          { lat: 52.3569, lon: 6.6628 },
        ],
      },
      viewport: {
        zoom: 16,
        center: { lat: 52.3568, lon: 6.6626 },
        pitch: 30,
        bearing: 15,
      },
    }))

    expect(afterMap.siteModel).toEqual(originalModel)
    expect(computeSiteModelFingerprint(afterMap.siteModel)).toBe(
      originalFingerprint,
    )
    expect(afterMap.layouts.views.map?.nodeCoordinates['grid-main']).toEqual({
      lat: 52.3567,
      lon: 6.6625,
    })

    // Physical site-model change MUST change fingerprint
    const changedModel = { ...originalModel, grid_export_limit_kw: 25 }
    expect(computeSiteModelFingerprint(changedModel)).not.toBe(
      originalFingerprint,
    )
  })

  it('losslessly round-trips full grid_canvas_state v3 while separating topology from layout', () => {
    const v3Fixture = makeFullV3State()
    const { siteModel, layouts } = fromGridCanvasStateV3(
      makeBefoSiteInput(),
      v3Fixture,
    )

    expect(siteModel.schema_version).toBe(SITE_MODEL_SCHEMA_VERSION)
    expect(layouts.schema_version).toBe(VIEW_LAYOUTS_SCHEMA_VERSION)

    // Topology lives in siteModel.connections without pixel waypoints
    expect(siteModel.connections).toHaveLength(3)
    const byId = Object.fromEntries(siteModel.connections.map((c) => [c.id, c]))
    expect(byId['edge-mv-tx1'].connection_type).toBe('ELECTRIC_AC')
    expect(byId['edge-mv-tx1'].params.rated_capacity_kw).toBe(250)
    expect(byId['edge-mv-tx1'].params.length_m).toBe(85)
    expect(byId['edge-mv-tx1'].params.voltage_kv).toBe(10)
    expect(byId['edge-mv-tx1'].params.cable_type).toBe('underground')
    expect('waypoints' in byId['edge-mv-tx1']).toBe(false)
    expect('waypoints' in byId['edge-mv-tx1'].params).toBe(false)

    expect(byId['edge-heat-loop'].connection_type).toBe('THERMAL_HEAT')
    expect(byId['edge-heat-loop'].label).toBe('DHW Loop')

    // Layout & unknown extension keys live strictly in layouts.views.schematic
    const schematic = layouts.views.schematic
    expect(schematic?.activeTool).toBe('arrow')
    expect(schematic?.edgeWaypoints['edge-mv-tx1']).toEqual([
      { x: 240, y: 180 },
      { x: 245, y: 200 },
    ])
    expect(schematic?.preservedV3Fields).toEqual({
      customTheme: 'dark-grid',
      snapGridPx: 16,
      experimentalMeta: { owner: 'tue-lab', flags: [true, false] },
    })

    // Exact lossless round-trip back to GridCanvasState v3
    const roundTripped = toGridCanvasStateV3(siteModel, layouts)
    expect(roundTripped).toEqual(v3Fixture)
    expect(roundTripped.layoutVersion).toBe(GRID_CANVAS_STATE_V3_LAYOUT_VERSION)
  })

  it('infers all carrier connection types and preserves carrier metadata on round-trip', () => {
    const v3In: GridCanvasStateV3Input = {
      version: 1,
      layoutVersion: 3,
      buildingNodePositions: {},
      nodePositions: {},
      nodeSizes: {},
      customEdges: [
        {
          id: 'c-dc',
          source: 'pv',
          sourceHandle: 'out',
          target: 'bess',
          targetHandle: 'in',
          carrier: 'dc',
          max_capacity_kw: 50,
        },
        {
          id: 'c-cool',
          source: 'hp',
          sourceHandle: 'cool',
          target: 'b1',
          targetHandle: 'cool',
          carrier: 'cooling',
          max_capacity_kw: 30,
        },
        {
          id: 'c-gas',
          source: 'gas-grid',
          sourceHandle: 'out',
          target: 'boiler',
          targetHandle: 'in',
          carrier: 'gas',
          max_capacity_kw: 120,
        },
        {
          id: 'c-h2',
          source: 'p2x',
          sourceHandle: 'out',
          target: 'h2-tank',
          targetHandle: 'in',
          carrier: 'hydrogen',
          max_capacity_kw: 40,
        },
      ] as unknown as GridCanvasStateV3Input['customEdges'],
      deletedEdgeIds: [],
      deletedNodeIds: [],
      expandedBuildingId: null,
      selectedTool: 'select',
      annotations: [],
    }

    const doc = fromGridCanvasStateV3(makeBefoSiteInput(), v3In)
    const connTypes = Object.fromEntries(
      doc.siteModel.connections.map((c) => [c.id, c.connection_type]),
    )
    expect(connTypes).toEqual({
      'c-dc': 'ELECTRIC_DC',
      'c-cool': 'THERMAL_COOLING',
      'c-gas': 'FUEL_GAS',
      'c-h2': 'HYDROGEN',
    })
    expect(toGridCanvasStateV3(doc.siteModel, doc.layouts)).toEqual(v3In)
  })

  it('handles empty, null, and partial v3 states cleanly', () => {
    const docEmpty = fromGridCanvasStateV3(makeBefoSiteInput(), {})
    const expectedDefault = {
      version: 1,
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
    }
    expect(toGridCanvasStateV3(docEmpty.siteModel, docEmpty.layouts)).toEqual(
      expectedDefault,
    )

    const docNull = fromGridCanvasStateV3(makeBefoSiteInput(), null)
    expect(toGridCanvasStateV3(docNull.siteModel, docNull.layouts)).toEqual(
      expectedDefault,
    )

    const docPartial = fromGridCanvasStateV3(makeBefoSiteInput(), {
      layoutVersion: 3,
      activeTool: 'shape',
      nodePositions: { g: { x: 0, y: 5 } },
    })
    expect(docPartial.layouts.views.schematic?.activeTool).toBe('shape')
    expect(docPartial.layouts.views.schematic?.preservedV3Fields).toEqual({
      activeTool: 'shape',
    })
  })

  it('validates Befo zero-export limit and rejects leaked layout keys or invalid specs', () => {
    const befo = createSiteModel(makeBefoSiteInput())
    expect(befo.grid_export_limit_kw).toBe(0)

    const validRes = validateSiteModel(befo)
    expect(validRes.valid).toBe(true)
    expect(validRes.errors).toEqual([])

    expect(() =>
      createSiteModel({ ...makeBefoSiteInput(), grid_export_limit_kw: -1 }),
    ).toThrow(/grid_export_limit_kw/)

    const polluted = {
      ...befo,
      nodePositions: { 'pv-roof': { x: 10, y: 20 } },
    }
    const pollutedRes = validateSiteModel(polluted)
    expect(pollutedRes.valid).toBe(false)
    expect(
      pollutedRes.errors.some((e) => e.code === 'FORBIDDEN_LAYOUT_FIELD'),
    ).toBe(true)

    const invalid = structuredClone(befo)
    invalid.assets.push({
      id: 'pv-roof',
      asset_type: 'UNKNOWN_ASSET' as unknown as 'SOLAR_PV',
      name: 'Invalid',
      params: {},
    })
    invalid.assets[1].params.tilt_deg = 180
    invalid.connections.push({
      id: 'conn-bad',
      connection_type: 'ELECTRIC_AC',
      source_id: 'grid-main',
      target_id: 'pv-roof',
      params: { rated_capacity_kw: -5, bidirectional: 'yes' as unknown as boolean },
    })

    const badRes = validateSiteModel(invalid)
    expect(badRes.valid).toBe(false)
    const codes = new Set(badRes.errors.map((e) => e.code))
    expect(codes.has('DUPLICATE_ASSET_ID')).toBe(true)
    expect(codes.has('UNKNOWN_ASSET_TYPE')).toBe(true)
    expect(codes.has('ABOVE_MAX')).toBe(true)
    expect(codes.has('BELOW_MIN')).toBe(true)
    expect(codes.has('INVALID_FIELD_TYPE')).toBe(true)
  })

  it('rejects non-finite coordinates and out-of-range geo bounds', () => {
    const badCoords = [
      { x: Number.NaN, y: 10 },
      { x: Number.POSITIVE_INFINITY, y: 10 },
      { x: 10, y: Number.NEGATIVE_INFINITY },
    ]

    for (const badCoord of badCoords) {
      expect(() =>
        fromGridCanvasStateV3(makeBefoSiteInput(), {
          layoutVersion: 3,
          nodePositions: { 'pv-roof': badCoord },
        }),
      ).toThrow(/finite number/)

      const doc = fromGridCanvasStateV3(makeBefoSiteInput(), {})
      expect(() =>
        updateViewLayout(doc, 'schematic', (view) => ({
          ...view,
          buildingNodePositions: { '1': badCoord },
        })),
      ).toThrow(/finite number/)
    }

    expect(() =>
      createViewLayouts({
        map: { nodeCoordinates: { pv: { lat: Number.NaN, lon: 5.4 } } },
      }),
    ).toThrow(/finite number/)

    expect(() =>
      fromGridCanvasStateV3(makeBefoSiteInput(), { layoutVersion: 2 }),
    ).toThrow(/layoutVersion/)

    expect(() =>
      validateViewLayouts({
        schema_version: '1.0',
        views: { map: { nodeCoordinates: { b1: { lat: 95, lon: 5 } } } },
      }),
    ).toThrow(/lat must be in/)

    expect(() =>
      validateViewLayouts({
        schema_version: '1.0',
        views: { map: { nodeCoordinates: { b1: { lat: 52, lon: -185 } } } },
      }),
    ).toThrow(/lon must be in/)
  })

  it('matches the exact Python SHA-256 golden fingerprint for canonical SiteModelV1', () => {
    const model = createSiteModel({
      site_id: 'site-befo-almelo',
      name: 'Befo Factory Almelo',
      country: 'NL',
      grid_import_limit_kw: 250,
      grid_export_limit_kw: 0,
      assets: [
        {
          id: 'pv-1',
          asset_type: 'SOLAR_PV',
          name: 'Roof PV',
          params: { capacity_kwp: 168 },
        },
      ],
      connections: [
        {
          id: 'conn-1',
          connection_type: 'ELECTRIC_AC',
          source_id: 'pv-1',
          target_id: 'grid-1',
          params: { rated_capacity_kw: 250, length_m: 12.5 },
        },
      ],
    })

    expect(canonicalJson(model)).toBe(
      '{"assets":[{"asset_type":"SOLAR_PV","id":"pv-1","name":"Roof PV",' +
        '"params":{"capacity_kwp":168}}],' +
        '"connections":[{"connection_type":"ELECTRIC_AC","id":"conn-1",' +
        '"params":{"length_m":12.5,"rated_capacity_kw":250},' +
        '"source_id":"pv-1","target_id":"grid-1"}],' +
        '"country":"NL","grid_export_limit_kw":0,"grid_import_limit_kw":250,' +
        '"name":"Befo Factory Almelo","schema_version":"1.0",' +
        '"site_id":"site-befo-almelo"}',
    )
    expect(computeSiteModelFingerprint(model)).toBe(GOLDEN_BEFO_FINGERPRINT)

    // Key-order and -0 invariance
    const reordered = {
      site_id: model.site_id,
      schema_version: model.schema_version,
      name: model.name,
      grid_import_limit_kw: 250.0,
      grid_export_limit_kw: -0,
      country: model.country,
      connections: model.connections,
      assets: model.assets,
    }
    expect(computeSiteModelFingerprint(reordered)).toBe(GOLDEN_BEFO_FINGERPRINT)
  })

  it('matches Python RFC 8785 (JCS) canonical numbers, UTF-16 key ordering, and SHA-256 digest', () => {
    expect(canonicalJson(0.00001)).toBe('0.00001')
    expect(canonicalJson(0.00005)).toBe('0.00005')
    expect(canonicalJson(0.000001)).toBe('0.000001')
    expect(canonicalJson(1e-7)).toBe('1e-7')
    expect(canonicalJson(-1e-7)).toBe('-1e-7')
    expect(canonicalJson(1.23e-10)).toBe('1.23e-10')
    expect(canonicalJson(1e20)).toBe('100000000000000000000')
    expect(canonicalJson(1e21)).toBe('1e+21')
    expect(canonicalJson(-0.0)).toBe('0')
    expect(canonicalJson(1.0)).toBe('1')
    expect(
      canonicalJson({ '🔋': 1, '￥': 2, a: 3, é: 4, '⚡': 5 }),
    ).toBe('{"a":3,"é":4,"⚡":5,"🔋":1,"￥":2}')

    const jcsModel = createSiteModel({
      site_id: 'site-jcs-parity',
      name: 'JCS Parity',
      country: 'NL',
      grid_import_limit_kw: 1e21,
      grid_export_limit_kw: -0,
      assets: [
        {
          id: 'a1',
          asset_type: 'SOLAR_PV',
          name: 'PV',
          params: {
            '🔋': 1,
            '￥': 2,
            a: 3,
            é: 4,
            '⚡': 5,
            f1: 0.00001,
            f2: 0.00005,
            f3: 0.000001,
            f4: 1e-7,
            f5: 1e21,
            f6: 1.0,
          },
        },
      ],
      connections: [],
    })
    expect(computeSiteModelFingerprint(jcsModel)).toBe(
      '3349a8f94664bdda22d77b546e2d34621b4352dbec4192b6a881dbf8e5e73a32',
    )
  })

  it('accepts explicit JSON null optional fields in v3 payloads matching Python digest', () => {
    const siteInput: SiteModelInput = {
      site_id: 'site-null-parity',
      name: 'Null Parity Site',
      country: 'NL',
      grid_import_limit_kw: 100,
      grid_export_limit_kw: 0,
      assets: [],
      connections: [],
    }
    const nullV3 = {
      version: 1,
      layoutVersion: 3,
      buildingNodePositions: { '1': { x: 10, y: 20 } },
      nodePositions: { g: { x: 0, y: 0 } },
      nodeSizes: { g: { width: 100, height: null } },
      customEdges: [
        {
          id: 'e-null',
          source: 'g',
          sourceHandle: 'out',
          target: 'b1',
          targetHandle: 'in',
          distance_meters: null,
          label: null,
          cable_type: null,
          voltage_level: null,
          max_capacity_kw: null,
          waypoints: null,
        },
      ],
      deletedEdgeIds: [],
      deletedNodeIds: [],
      expandedBuildingId: null,
      selectedTool: 'select',
      annotations: [
        {
          id: 'h1',
          type: 'highlight',
          position: { x: 1, y: 2 },
          size: { width: 50, height: 30 },
          label: null,
        },
        {
          id: 'a1',
          type: 'arrow',
          source: 'g',
          target: 'b1',
          label: null,
        },
      ],
      grid_scale_meters: null,
      dismissed_suggestions: null,
      viewport: null,
    } as unknown as GridCanvasStateV3Input

    const doc = fromGridCanvasStateV3(siteInput, nullV3)
    expect(computeSiteModelFingerprint(doc.siteModel)).toBe(
      '8417dde4719bab0b26670f6c91ac1173c2acc2488c9ea62c777c60667178a762',
    )
    expect('height' in (doc.layouts.views.schematic?.nodeSizes.g ?? {})).toBe(
      false,
    )
    expect(doc.layouts.views.schematic?.viewport).toBeUndefined()
    expect(doc.siteModel.connections[0].params).toEqual({})

    // Also accept explicit null optional views / map fields
    const layoutsWithNulls = validateViewLayouts({
      schema_version: '1.0',
      views: {
        schematic: null,
        map: {
          nodeCoordinates: { g: { lat: 52.35, lon: 6.66 } },
          edgeRoutes: null,
          viewport: { zoom: 12, center: { lat: 52.35, lon: 6.66 }, pitch: null, bearing: null },
        },
      },
    })
    expect(layoutsWithNulls.views.schematic).toBeUndefined()
    expect(layoutsWithNulls.views.map?.edgeRoutes).toBeUndefined()
    expect(layoutsWithNulls.views.map?.viewport?.pitch).toBeUndefined()
  })

  it('covers validation error branches, UTF-8 hashing, and schematic/map layout edge cases', () => {
    // UTF-8 multibyte hashing (2-byte, 3-byte, 4-byte code points)
    const unicodeModel = createSiteModel({
      ...makeBefoSiteInput(),
      name: 'Café Almelo ⚡ 🔋',
    })
    expect(computeSiteModelFingerprint(unicodeModel)).toMatch(/^[0-9a-f]{64}$/)

    // Non-finite canonicalization rejected
    expect(() => canonicalJson(Number.NaN)).toThrow(/non-finite/)
    expect(() => canonicalJson(undefined)).toThrow(/Unsupported/)

    // createSiteModel empty string guards
    expect(() =>
      createSiteModel({ ...makeBefoSiteInput(), site_id: '  ' }),
    ).toThrow(/site_id/)
    expect(() =>
      createSiteModel({ ...makeBefoSiteInput(), name: '' }),
    ).toThrow(/name/)
    expect(() =>
      createSiteModel({ ...makeBefoSiteInput(), country: '' }),
    ).toThrow(/country/)

    // validateSiteModel structural errors + optional connection capacity warning
    expect(validateSiteModel(null).valid).toBe(false)
    const structural = validateSiteModel(
      {
        schema_version: '0.9',
        site_id: '',
        name: '',
        country: '',
        grid_import_limit_kw: -10,
        grid_export_limit_kw: Number.NaN,
        assets: [
          'bad-entry',
          { id: '', asset_type: 'SOLAR_PV', name: 'A', params: 'not-obj' },
          {
            id: 'pv-missing',
            asset_type: 'SOLAR_PV',
            name: 'B',
            params: { tilt_deg: Number.POSITIVE_INFINITY },
          },
        ],
        connections: [
          'bad-conn',
          {
            id: '',
            connection_type: 'UNKNOWN_CONN',
            source_id: '',
            target_id: '',
            params: {},
          },
          {
            id: 'c1',
            connection_type: 'ELECTRIC_AC',
            source_id: 'a',
            target_id: 'b',
            params: {},
          },
          {
            id: 'c1',
            connection_type: 'ELECTRIC_AC',
            source_id: 'a',
            target_id: 'b',
            params: { rated_capacity_kw: 10 },
          },
        ],
      },
      { requireConnectionCapacity: false },
    )
    expect(structural.valid).toBe(false)
    expect(structural.warnings.some((w) => w.code === 'MISSING_REQUIRED_FIELD')).toBe(
      true,
    )
    const errCodes = new Set(structural.errors.map((e) => e.code))
    expect(errCodes.has('INVALID_SCHEMA_VERSION')).toBe(true)
    expect(errCodes.has('INVALID_GRID_LIMIT')).toBe(true)
    expect(errCodes.has('INVALID_PARAMS')).toBe(true)
    expect(errCodes.has('NON_FINITE_NUMBER')).toBe(true)
    expect(errCodes.has('DUPLICATE_CONNECTION_ID')).toBe(true)
    expect(errCodes.has('UNKNOWN_CONNECTION_TYPE')).toBe(true)

    // validateViewLayouts & updateViewLayout initialization from empty views
    const emptyDoc = {
      siteModel: createSiteModel(makeBefoSiteInput()),
      layouts: createViewLayouts(),
    }
    const withSchematic = updateViewLayout(emptyDoc, 'schematic', (view) => ({
      ...view,
      nodePositions: { a: { x: 1, y: 2 } },
    }))
    expect(withSchematic.layouts.views.schematic?.nodePositions.a).toEqual({
      x: 1,
      y: 2,
    })

    // v3 edge overwriting existing siteInput connection ID + connection_type fallback
    const merged = fromGridCanvasStateV3(
      {
        ...makeBefoSiteInput(),
        connections: [
          {
            id: 'e-dup',
            connection_type: 'ELECTRIC_AC',
            source_id: 'a',
            target_id: 'b',
            params: { rated_capacity_kw: 10 },
          },
        ],
      },
      {
        layoutVersion: 3,
        customEdges: [
          {
            id: 'e-dup',
            source: 'a',
            sourceHandle: 'out',
            target: 'b',
            targetHandle: 'in',
            connection_type: 'FUEL_GAS',
          } as unknown as GridCanvasStateV3Input['customEdges'] extends
            | Array<infer T>
            | undefined
            ? T
            : never,
        ],
      },
    )
    expect(merged.siteModel.connections).toHaveLength(1)
    expect(merged.siteModel.connections[0].connection_type).toBe('FUEL_GAS')

    // Invalid layout / annotation / edge inputs throw
    expect(() => validateViewLayouts(null)).toThrow(/must be an object/)
    expect(() =>
      validateViewLayouts({ schema_version: '2.0', views: {} }),
    ).toThrow(/schema_version/)
    expect(() =>
      validateViewLayouts({ schema_version: '1.0', views: 'bad' }),
    ).toThrow(/views/)
    expect(() =>
      createViewLayouts({
        schematic: { activeTool: 'laser' as unknown as 'select' },
      }),
    ).toThrow(/activeTool/)
    expect(() =>
      createViewLayouts({
        schematic: {
          annotations: [
            { id: 'bad', type: 'polygon' } as unknown as NonNullable<
              GridCanvasStateV3Input['annotations']
            >[number],
          ],
        },
      }),
    ).toThrow(/unsupported/)
    expect(() =>
      createViewLayouts({
        schematic: {
          nodeSizes: { a: { width: 0 } },
        },
      }),
    ).toThrow(/width must be > 0/)
    expect(() =>
      fromGridCanvasStateV3(makeBefoSiteInput(), {
        layoutVersion: 3,
        version: 9 as unknown as 1,
      }),
    ).toThrow(/version/)
    expect(() =>
      fromGridCanvasStateV3(makeBefoSiteInput(), {
        layoutVersion: 3,
        customEdges: [
          {
            id: 'e1',
            source: 'a',
            sourceHandle: 'out',
            target: 'b',
            targetHandle: 'in',
            cable_type: 'wireless' as unknown as 'overhead',
          },
        ],
      }),
    ).toThrow(/cable_type/)
  })

  it('guards plain-object lookups against Object.prototype keys', () => {
    // validateSiteModel: asset_type: 'toString' and connection_type: 'constructor'
    const protoModel = {
      ...createSiteModel(makeBefoSiteInput()),
      assets: [
        {
          id: 'asset-proto',
          asset_type: 'toString',
          name: 'Proto Asset',
          params: {},
        },
      ],
      connections: [
        {
          id: 'conn-proto',
          connection_type: 'constructor',
          source_id: 'grid-main',
          target_id: 'asset-proto',
          params: {},
        },
      ],
    }

    const res = validateSiteModel(protoModel)
    expect(res.valid).toBe(false)
    expect(res.errors).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          path: 'assets[0].asset_type',
          code: 'UNKNOWN_ASSET_TYPE',
        }),
        expect.objectContaining({
          path: 'connections[0].connection_type',
          code: 'UNKNOWN_CONNECTION_TYPE',
        }),
      ]),
    )

    // inferConnectionType (via fromGridCanvasStateV3): carrier: 'constructor' & connection_type: 'valueOf'
    const doc = fromGridCanvasStateV3(makeBefoSiteInput(), {
      layoutVersion: 3,
      customEdges: [
        {
          id: 'e-proto-carrier',
          source: 'grid-main',
          sourceHandle: 'out',
          target: 'pv-roof',
          targetHandle: 'in',
          carrier: 'constructor',
        } as unknown as NonNullable<
          GridCanvasStateV3Input['customEdges']
        >[number],
        {
          id: 'e-proto-conntype',
          source: 'grid-main',
          sourceHandle: 'out',
          target: 'bess-1',
          targetHandle: 'in',
          connection_type: 'valueOf',
        } as unknown as NonNullable<
          GridCanvasStateV3Input['customEdges']
        >[number],
      ],
    })

    expect(doc.siteModel.connections).toHaveLength(2)
    expect(doc.siteModel.connections[0].connection_type).toBe('ELECTRIC_AC')
    expect(typeof doc.siteModel.connections[0].connection_type).toBe('string')
    expect(doc.siteModel.connections[1].connection_type).toBe('ELECTRIC_AC')
    expect(typeof doc.siteModel.connections[1].connection_type).toBe('string')

    // toGridCanvasStateV3: conn.id: 'toString' must not leak Object.prototype.toString as waypoints
    const siteWithProtoConnId = createSiteModel({
      ...makeBefoSiteInput(),
      connections: [
        {
          id: 'toString',
          connection_type: 'ELECTRIC_AC',
          source_id: 'grid-main',
          target_id: 'pv-roof',
          params: { rated_capacity_kw: 100 },
        },
      ],
    })
    const emptyLayouts = createViewLayouts({
      schematic: {
        edgeWaypoints: {},
        preservedEdgeFields: {},
      },
    })

    const v3Out = toGridCanvasStateV3(siteWithProtoConnId, emptyLayouts)
    expect(v3Out.customEdges).toHaveLength(1)
    const convertedEdge = v3Out.customEdges[0]
    expect(convertedEdge.id).toBe('toString')
    expect(Object.hasOwn(convertedEdge, 'waypoints')).toBe(false)
    expect(convertedEdge.waypoints).toBeUndefined()
  })
})
