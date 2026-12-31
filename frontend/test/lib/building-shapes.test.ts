import { describe, expect, it } from 'vitest'

import type { Building } from '@/lib/api'
import { clampArea, containsPoint, covers, mergeShapes, osmShapeFrom, overlapsNetherlands, pickBuildingPart, placeBuildings, shapesFrom, type BuildingShape, type LonLat } from '@/lib/building-shapes'

const building = (id: number, at: LonLat | null, overrides: Partial<Building> = {}): Building => ({
  id,
  name: `Building ${id}`,
  building_type: 'OFFICE',
  floor_area_m2: 800,
  num_floors: 2,
  construction_year: 2000,
  height_m: null,
  latitude: at ? at[1] : null,
  longitude: at ? at[0] : null,
  is_energy_hub: false,
  connected_to_network: true,
  heating_demand_kwh_m2_yr: null,
  cooling_demand_kwh_m2_yr: null,
  electricity_demand_kwh_m2_yr: null,
  environment_id: 1,
  ...overrides,
})

// a square about 22 m by 22 m around `centre`
const square = (id: string, centre: LonLat): BuildingShape => {
  const [x, y] = centre
  const ring: LonLat[] = [[x - 0.00016, y - 0.0001], [x + 0.00016, y - 0.0001], [x + 0.00016, y + 0.0001], [x - 0.00016, y + 0.0001], [x - 0.00016, y - 0.0001]]
  return { id, parts: [{ polygon: [ring], height: 9 }], centre }
}

describe('placeBuildings', () => {
  const west = square('west', [5.48, 51.442])
  const east = square('east', [5.481, 51.442])

  it('gives a building the registered shape its point lies in', () => {
    const [placed] = placeBuildings([building(1, [5.48108, 51.44204])], [west, east])

    expect(placed.shape).toBe(east)
    expect(placed.boxed).toBe(false)
  })

  it('never gives two buildings the same shape', () => {
    const placed = placeBuildings([building(1, [5.48, 51.442]), building(2, [5.48002, 51.44201])], [west])

    expect(placed[0].shape).toBe(west)
    expect(placed[1].boxed).toBe(true)
  })

  it('draws a box sized from the floor area when no registered building is near', () => {
    const [placed] = placeBuildings([building(1, [5.49, 51.45])], [west, east])
    const [ring] = placed.shape.parts[0].polygon
    const widthM = (ring[1][0] - ring[0][0]) * 111320 * Math.cos((51.45 * Math.PI) / 180)

    expect(placed.boxed).toBe(true)
    expect(widthM).toBeCloseTo(20, 1) // 800 m² over 2 floors is a 20 m square
    expect(placed.shape.parts[0].height).toBe(6)
  })

  it('leaves out a building that has no saved point', () => {
    expect(placeBuildings([building(1, null)], [west])).toEqual([])
  })
})

describe('shapesFrom', () => {
  const ring = square('x', [5.48, 51.442]).parts[0].polygon[0]
  const feature = (id: unknown, roof: unknown, geometry: unknown = { type: 'Polygon', coordinates: [ring] }) => ({ geometry, properties: { identificatie: id, b3_z_dak_70p: roof, b3_z_maaiveld: 16 } })

  it('joins the parts of one registered building and measures height from the ground', () => {
    const shapes = shapesFrom({ features: [feature('a', 28), feature('a', 22), feature('b', 19.5)] })

    expect(shapes.map((shape) => [shape.id, shape.parts.map((part) => part.height)])).toEqual([['a', [12, 6]], ['b', [3.5]]])
  })

  it('leaves out anything that is not a usable outline', () => {
    expect(shapesFrom({ features: [feature(7, 28), feature('a', 28, { type: 'Point', coordinates: [5.48, 51.442] }), feature('b', 28, { type: 'Polygon', coordinates: [[[5.48, 'x']]] }), null] })).toEqual([])
    expect(shapesFrom('not a collection')).toEqual([])
  })
})

describe('clampArea', () => {
  it('cuts a wide, tilted view down to the radius around its centre and leaves a small view alone', () => {
    const [west, south, east, north] = clampArea([5.3, 51.3, 5.7, 51.6], [5.48, 51.44], 600)

    expect((east - west) * 111320 * Math.cos((51.44 * Math.PI) / 180)).toBeCloseTo(1200, -1)
    expect((north - south) * 110540).toBeCloseTo(1200, -1)
    expect(clampArea([5.479, 51.439, 5.481, 51.441], [5.48, 51.44], 600)).toEqual([5.479, 51.439, 5.481, 51.441])
  })
})

describe('overlapsNetherlands and covers', () => {
  it('skips views that cannot hold a Dutch building', () => {
    expect(overlapsNetherlands([5.47, 51.44, 5.49, 51.45])).toBe(true)
    expect(overlapsNetherlands([-74.01, 40.7, -74.0, 40.71])).toBe(false)
  })

  it('knows when a loaded area already holds a view', () => {
    expect(covers([5.4, 51.4, 5.6, 51.5], [5.47, 51.44, 5.49, 51.45])).toBe(true)
    expect(covers([5.47, 51.44, 5.49, 51.45], [5.46, 51.44, 5.49, 51.45])).toBe(false)
  })
})

describe('mergeShapes', () => {
  const shape = (id: string): BuildingShape => square(id, [5.48, 51.442])

  it('keeps the shape it already knew and drops the least recently seen past the limit', () => {
    const known = new Map<string, BuildingShape>()
    const first = shape('a')
    mergeShapes(known, [first, shape('b'), shape('c')], 3)
    const all = mergeShapes(known, [shape('a'), shape('d')], 3)

    expect(all.map((s) => s.id)).toEqual(['c', 'a', 'd'])
    expect(all[1]).toBe(first)
  })
})

describe('OpenStreetMap building selection', () => {
  const shape = square('paris', [2.2945, 48.8584])

  it('uses the clicked worldwide footprint and mapped roof height for creation', () => {
    const picked = osmShapeFrom({ id: 42, geometry: { type: 'Polygon', coordinates: shape.parts[0].polygon }, properties: { render_height: 18 } })!
    expect(picked.id).toBe('osm-42')
    expect(picked.parts[0].height).toBe(18)
    expect(containsPoint(picked, picked.centre)).toBe(true)
    expect(placeBuildings([building(3, picked.centre)], [picked])[0]).toMatchObject({ boxed: false, shape: picked })
  })

  it('keeps multipart buildings together and does not treat courtyards as existing buildings', () => {
    const hole = square('courtyard', shape.centre).parts[0].polygon[0].map(([x, y]): LonLat => [shape.centre[0] + (x - shape.centre[0]) / 2, shape.centre[1] + (y - shape.centre[1]) / 2])
    const picked = osmShapeFrom({ geometry: { type: 'MultiPolygon', coordinates: [[shape.parts[0].polygon[0], hole], square('annex', [2.295, 48.8584]).parts[0].polygon] } })!
    expect(picked.parts).toHaveLength(2)
    expect(containsPoint(picked, shape.centre)).toBe(false)
    expect(containsPoint(picked, [2.295, 48.8584])).toBe(true)
  })

  it.each([null, [], [[[0, 0], [1, 0], [NaN, 1], [0, 0]]]])('rejects malformed or non-finite footprints: %j', (coordinates) => {
    expect(osmShapeFrom({ geometry: { type: 'Polygon', coordinates } })).toBeNull()
  })
})

describe('pickBuildingPart', () => {
  const west = square('west', [2.294, 48.8584])
  const east = square('east', [2.295, 48.8584])
  const merged: BuildingShape = { id: 'merged-tile-feature', centre: west.centre, parts: [...west.parts, ...east.parts] }

  it('selects only the clicked roof, not all buildings merged into a tile feature', () => {
    const picked = pickBuildingPart(merged, west.centre, east.centre)!
    expect(picked.parts).toEqual(east.parts)
    expect(picked.centre[0]).toBeGreaterThan(2.2945)
  })

  it('selects the nearest wall when the pointer ray crosses several buildings', () => {
    const picked = pickBuildingPart(merged, [2.293, 48.8584], [2.296, 48.8584])!
    expect(picked.parts).toEqual(east.parts)
  })

  it('does not add an unrelated part when the pointer ray misses every footprint', () => {
    expect(pickBuildingPart(merged, [2.293, 48.86], [2.296, 48.86])).toBeNull()
  })
})
