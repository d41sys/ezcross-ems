import type { Building } from '@/lib/api/environments'

/** [longitude, latitude]: the order maps and GeoJSON use. */
export type LonLat = [number, number]

/** One registered building: its outline on the ground, part by part, and how tall each part stands. */
export interface BuildingShape {
  id: string
  parts: { polygon: LonLat[][]; height: number }[]
  centre: LonLat
}

export interface PlacedBuilding {
  building: Building
  shape: BuildingShape
  /** No registered building matched the saved point; the shape is a box sized from the floor area. */
  boxed: boolean
}

const SNAP_M = 30
const STOREY_M = 3
const M_PER_DEG_LAT = 110540
const mPerDegLon = (lat: number) => 111320 * Math.cos((lat * Math.PI) / 180)

export const metresBetween = (a: LonLat, b: LonLat) => Math.hypot((a[0] - b[0]) * mPerDegLon(a[1]), (a[1] - b[1]) * M_PER_DEG_LAT)

export const pointOf = (place: { latitude: number | null; longitude: number | null } | null): LonLat | null =>
  place && place.latitude != null && place.longitude != null ? [place.longitude, place.latitude] : null

const inside = ([x, y]: LonLat, ring: LonLat[]) => {
  let hit = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i]
    const [xj, yj] = ring[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit
  }
  return hit
}

const centreOf = (parts: BuildingShape['parts']): LonLat => {
  const points = parts.flatMap((part) => part.polygon[0])
  return [points.reduce((sum, p) => sum + p[0], 0) / points.length, points.reduce((sum, p) => sum + p[1], 0) / points.length]
}

/** Whether a saved point is in this footprint, excluding courtyards. */
export const containsPoint = (shape: BuildingShape, at: LonLat) =>
  shape.parts.some(({ polygon }) => polygon.every((ring, index) => index === 0 ? inside(at, ring) : !inside(at, ring)))

/** A rendered OpenStreetMap footprint, also usable where there is no 3DBAG coverage. */
export function osmShapeFrom(feature: {
  id?: unknown
  geometry?: { type?: unknown; coordinates?: unknown }
  properties?: Record<string, unknown> | null
}): BuildingShape | null {
  const { geometry, properties } = feature
  const polygons = geometry?.type === 'Polygon' ? [geometry.coordinates] : geometry?.type === 'MultiPolygon' ? geometry.coordinates : null
  if (!Array.isArray(polygons) || polygons.length === 0) return null
  const roof = properties?.render_height
  const height = typeof roof === 'number' && Number.isFinite(roof) && roof >= 0 ? roof : 0
  const parts: BuildingShape['parts'] = []
  for (const polygon of polygons) {
    if (!Array.isArray(polygon) || polygon.length === 0 || !polygon.every(isRing)) return null
    if (polygon.some((ring) => ring.some(([x, y]) => !Number.isFinite(x) || !Number.isFinite(y)))) return null
    parts.push({ polygon, height })
  }
  return { id: `osm-${feature.id ?? parts[0].polygon[0][0].join(':')}`, parts, centre: centreOf(parts) }
}

/**
 * Vector tiles may merge unrelated footprints into a MultiPolygon. Pick the single volume
 * intersected nearest the camera, along the pointer's ground-to-roof ray, including wall hits.
 */
export function pickBuildingPart(shape: BuildingShape, ground: LonLat, roof: LonLat): BuildingShape | null {
  if (shape.parts.length === 1) return shape
  const dx = roof[0] - ground[0]
  const dy = roof[1] - ground[1]
  let chosen = -1
  let nearest = -1
  for (let index = 0; index < shape.parts.length; index++) {
    const { polygon } = shape.parts[index]
    let hit = polygon.every((ring, hole) => hole === 0 ? inside(roof, ring) : !inside(roof, ring)) ? 1 : -1
    if (hit === 1) {
      chosen = index
      break
    }
    for (const ring of polygon) {
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [ax, ay] = ring[j]
        const ex = ring[i][0] - ax
        const ey = ring[i][1] - ay
        const denominator = dx * ey - dy * ex
        if (denominator === 0) continue
        const rx = ax - ground[0]
        const ry = ay - ground[1]
        const t = (rx * ey - ry * ex) / denominator
        const u = (rx * dy - ry * dx) / denominator
        if (t >= 0 && t <= 1 && u >= 0 && u <= 1) hit = Math.max(hit, t)
      }
    }
    if (hit > nearest) {
      nearest = hit
      chosen = index
    }
  }
  if (chosen < 0) return null
  const parts = [shape.parts[chosen]]
  return { id: `${shape.id}:${chosen}`, parts, centre: centreOf(parts) }
}

interface BagFeature {
  geometry?: { type?: unknown; coordinates?: unknown }
  properties?: { identificatie?: unknown; b3_h_70p?: unknown; b3_h_maaiveld?: unknown }
}

const isRing = (ring: unknown): ring is LonLat[] => Array.isArray(ring) && ring.length >= 4 && ring.every((p) => Array.isArray(p) && typeof p[0] === 'number' && typeof p[1] === 'number')

/** A 3DBAG answer as shapes: the parts of one registered building become one shape. Anything malformed is left out. */
export function shapesFrom(collection: unknown): BuildingShape[] {
  const features = collection && typeof collection === 'object' && 'features' in collection ? collection.features : null
  if (!Array.isArray(features)) return []
  const parts = new Map<string, BuildingShape['parts']>()
  for (const feature of features as BagFeature[]) {
    const { geometry, properties } = feature ?? {}
    const polygon = geometry?.coordinates
    const id = properties?.identificatie
    if (geometry?.type !== 'Polygon' || typeof id !== 'string' || !Array.isArray(polygon) || polygon.length === 0 || !polygon.every(isRing)) continue
    const roof = properties?.b3_h_70p
    const ground = properties?.b3_h_maaiveld
    const height = typeof roof === 'number' && typeof ground === 'number' ? Math.max(STOREY_M, roof - ground) : 2 * STOREY_M
    parts.set(id, [...(parts.get(id) ?? []), { polygon, height }])
  }
  return [...parts].map(([id, list]) => ({ id, parts: list, centre: centreOf(list) }))
}

/** West, south, east, north in degrees. */
export type Area = [number, number, number, number]

/** `area` cut down to at most `halfM` metres either side of `centre`: a tilted camera sees far further than a request should cover. */
export function clampArea(area: Area, centre: LonLat, halfM: number): Area {
  const dLon = halfM / mPerDegLon(centre[1])
  const dLat = halfM / M_PER_DEG_LAT
  return [Math.max(area[0], centre[0] - dLon), Math.max(area[1], centre[1] - dLat), Math.min(area[2], centre[0] + dLon), Math.min(area[3], centre[1] + dLat)]
}

export const covers = (outer: Area, inner: Area) => outer[0] <= inner[0] && outer[1] <= inner[1] && outer[2] >= inner[2] && outer[3] >= inner[3]

// a rough box around the Netherlands: where asking 3DBAG can find anything. Parts of Belgium and Germany lie inside it and simply answer empty.
const NETHERLANDS: Area = [3.3, 50.7, 7.25, 53.6]
export const overlapsNetherlands = (area: Area) => area[0] <= NETHERLANDS[2] && area[2] >= NETHERLANDS[0] && area[1] <= NETHERLANDS[3] && area[3] >= NETHERLANDS[1]

/**
 * Adds newly loaded shapes to `known` (shapes already known keep their identity) and drops the least recently seen
 * past `limit`, so panning around does not grow the map without end. Returns everything now known.
 */
export function mergeShapes(known: Map<string, BuildingShape>, found: BuildingShape[], limit: number): BuildingShape[] {
  for (const shape of found) {
    const have = known.get(shape.id)
    known.delete(shape.id)
    known.set(shape.id, have ?? shape)
  }
  for (const id of known.keys()) {
    if (known.size <= limit) break
    known.delete(id)
  }
  return [...known.values()]
}

function boxOf(building: Building, at: LonLat): BuildingShape {
  const half = Math.sqrt(Math.max(building.floor_area_m2 / Math.max(building.num_floors, 1), 25)) / 2
  const dx = half / mPerDegLon(at[1])
  const dy = half / M_PER_DEG_LAT
  const ring: LonLat[] = [[at[0] - dx, at[1] - dy], [at[0] + dx, at[1] - dy], [at[0] + dx, at[1] + dy], [at[0] - dx, at[1] + dy], [at[0] - dx, at[1] - dy]]
  return { id: `box-${building.id}`, parts: [{ polygon: [ring], height: building.height_m ?? Math.max(building.num_floors, 1) * STOREY_M }], centre: at }
}

/**
 * Gives every building with a saved point its shape. A point saved by placing the building on the map is a shape's
 * centre; a typed-in one lies inside the building or just beside it. A building that matches nothing gets a box at
 * its point. No two buildings share a shape, and a building without a point is left out.
 */
export function placeBuildings(buildings: Building[], shapes: BuildingShape[]): PlacedBuilding[] {
  const taken = new Set<BuildingShape>()
  return buildings.flatMap((building): PlacedBuilding[] => {
    const at = pointOf(building)
    if (!at) return []
    const free = shapes.filter((shape) => !taken.has(shape))
    const nearest = free.reduce<BuildingShape | undefined>((best, shape) => (!best || metresBetween(shape.centre, at) < metresBetween(best.centre, at) ? shape : best), undefined)
    const gap = nearest ? metresBetween(nearest.centre, at) : Infinity
    const shape = (gap < 1 ? nearest : undefined) ?? free.find((candidate) => candidate.parts.some((part) => inside(at, part.polygon[0]))) ?? (gap < SNAP_M ? nearest : undefined)
    if (!shape) return [{ building, shape: boxOf(building, at), boxed: true }]
    taken.add(shape)
    return [{ building, shape, boxed: false }]
  })
}
