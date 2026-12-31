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
const MAX_SAFE_LAT = 89.999

const clampLon = (value: number) => Math.max(-180, Math.min(180, value))
const clampLat = (value: number) => Math.max(-90, Math.min(90, value))

const isFiniteLonLat = (point: unknown): point is LonLat =>
  Array.isArray(point) &&
  point.length >= 2 &&
  typeof point[0] === 'number' &&
  typeof point[1] === 'number' &&
  Number.isFinite(point[0]) &&
  Number.isFinite(point[1])

const isValidArea = (area: unknown): area is Area =>
  Array.isArray(area) &&
  area.length === 4 &&
  area.every((n) => typeof n === 'number' && Number.isFinite(n)) &&
  area[0] <= area[2] &&
  area[1] <= area[3]

const mPerDegLon = (lat: number) => {
  const safeLat = Number.isFinite(lat) ? Math.max(-MAX_SAFE_LAT, Math.min(MAX_SAFE_LAT, lat)) : 0
  return Math.max(1e-6, 111320 * Math.cos((safeLat * Math.PI) / 180))
}

export const metresBetween = (a: LonLat, b: LonLat) => {
  if (!isFiniteLonLat(a) || !isFiniteLonLat(b)) return Infinity
  return Math.hypot((a[0] - b[0]) * mPerDegLon(a[1]), (a[1] - b[1]) * M_PER_DEG_LAT)
}

export const pointOf = (place: { latitude: number | null; longitude: number | null } | null): LonLat | null =>
  place &&
  typeof place.latitude === 'number' &&
  typeof place.longitude === 'number' &&
  Number.isFinite(place.latitude) &&
  Number.isFinite(place.longitude) &&
  Math.abs(place.latitude) <= 90 &&
  Math.abs(place.longitude) <= 180
    ? [place.longitude, place.latitude]
    : null

const inside = (point: LonLat, ring: LonLat[]) => {
  if (!isFiniteLonLat(point) || !Array.isArray(ring) || ring.length < 3) return false
  const [x, y] = point
  let hit = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const pi = ring[i]
    const pj = ring[j]
    if (!isFiniteLonLat(pi) || !isFiniteLonLat(pj)) return false
    const [xi, yi] = pi
    const [xj, yj] = pj
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit
  }
  return hit
}

const centreOf = (parts: BuildingShape['parts']): LonLat => {
  const points = Array.isArray(parts)
    ? parts.flatMap((part) => (Array.isArray(part?.polygon?.[0]) ? part.polygon[0].filter(isFiniteLonLat) : []))
    : []
  if (points.length === 0) return [0, 0]
  return [points.reduce((sum, p) => sum + p[0], 0) / points.length, points.reduce((sum, p) => sum + p[1], 0) / points.length]
}

/** Whether a saved point is in this footprint, excluding courtyards. */
export const containsPoint = (shape: BuildingShape, at: LonLat) =>
  Boolean(
    shape &&
      Array.isArray(shape.parts) &&
      isFiniteLonLat(at) &&
      shape.parts.some(
        ({ polygon }) =>
          Array.isArray(polygon) &&
          polygon.length > 0 &&
          polygon.every((ring, index) => (index === 0 ? inside(at, ring) : !inside(at, ring))),
      ),
  )

/** A rendered OpenStreetMap footprint, also usable where there is no 3DBAG coverage. */
export function osmShapeFrom(feature: {
  id?: unknown
  geometry?: { type?: unknown; coordinates?: unknown }
  properties?: Record<string, unknown> | null
}): BuildingShape | null {
  if (!feature || typeof feature !== 'object') return null
  const { geometry, properties } = feature
  const polygons = geometry?.type === 'Polygon' ? [geometry.coordinates] : geometry?.type === 'MultiPolygon' ? geometry.coordinates : null
  if (!Array.isArray(polygons) || polygons.length === 0) return null
  const roof = properties?.render_height
  const height = typeof roof === 'number' && Number.isFinite(roof) && roof >= 0 ? roof : 0
  const parts: BuildingShape['parts'] = []
  for (const polygon of polygons) {
    if (!Array.isArray(polygon) || polygon.length === 0 || !polygon.every(isRing)) return null
    parts.push({ polygon, height })
  }
  return { id: `osm-${feature.id ?? parts[0].polygon[0][0].join(':')}`, parts, centre: centreOf(parts) }
}

/**
 * Vector tiles may merge unrelated footprints into a MultiPolygon. Pick the single volume
 * intersected nearest the camera, along the pointer's ground-to-roof ray, including wall hits.
 */
export function pickBuildingPart(shape: BuildingShape, ground: LonLat, roof: LonLat): BuildingShape | null {
  if (!shape || !Array.isArray(shape.parts) || shape.parts.length === 0) return null
  if (!isFiniteLonLat(ground) || !isFiniteLonLat(roof)) return null
  if (shape.parts.length === 1) return shape
  const dx = roof[0] - ground[0]
  const dy = roof[1] - ground[1]
  let chosen = -1
  let nearest = -1
  for (let index = 0; index < shape.parts.length; index++) {
    const polygon = shape.parts[index]?.polygon
    if (!Array.isArray(polygon) || polygon.length === 0) continue
    let hit = polygon.every((ring, hole) => (hole === 0 ? inside(roof, ring) : !inside(roof, ring))) ? 1 : -1
    if (hit === 1) {
      chosen = index
      break
    }
    for (const ring of polygon) {
      if (!Array.isArray(ring) || ring.length < 3) continue
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const pi = ring[i]
        const pj = ring[j]
        if (!isFiniteLonLat(pi) || !isFiniteLonLat(pj)) continue
        const [ax, ay] = pj
        const ex = pi[0] - ax
        const ey = pi[1] - ay
        const denominator = dx * ey - dy * ex
        if (!Number.isFinite(denominator) || denominator === 0) continue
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
  properties?: { identificatie?: unknown; b3_z_dak_70p?: unknown; b3_z_maaiveld?: unknown }
}

const isRing = (ring: unknown): ring is LonLat[] => Array.isArray(ring) && ring.length >= 4 && ring.every(isFiniteLonLat)

/** A 3DBAG answer as shapes: the parts of one registered building become one shape. Anything malformed is left out. */
export function shapesFrom(collection: unknown): BuildingShape[] {
  const features = collection && typeof collection === 'object' && 'features' in collection ? collection.features : null
  if (!Array.isArray(features)) return []
  const parts = new Map<string, BuildingShape['parts']>()
  for (const feature of features as BagFeature[]) {
    const { geometry, properties } = feature ?? {}
    const polygon = geometry?.coordinates
    const rawId = properties?.identificatie
    const id = typeof rawId === 'string' ? rawId.trim() : ''
    if (geometry?.type !== 'Polygon' || !id || !Array.isArray(polygon) || polygon.length === 0 || !polygon.every(isRing)) continue
    const roof = properties?.b3_z_dak_70p
    const ground = properties?.b3_z_maaiveld
    const height =
      typeof roof === 'number' && typeof ground === 'number' && Number.isFinite(roof) && Number.isFinite(ground)
        ? Math.max(STOREY_M, roof - ground)
        : 2 * STOREY_M
    parts.set(id, [...(parts.get(id) ?? []), { polygon, height }])
  }
  return [...parts].map(([id, list]) => ({ id, parts: list, centre: centreOf(list) }))
}

/** West, south, east, north in degrees. */
export type Area = [number, number, number, number]

/** `area` cut down to at most `halfM` metres either side of `centre`: a tilted camera sees far further than a request should cover. */
export function clampArea(area: Area, centre: LonLat, halfM: number): Area {
  const areaFinite = Array.isArray(area) && area.length === 4 && area.every((n) => typeof n === 'number' && Number.isFinite(n))
  const centreFinite = isFiniteLonLat(centre)

  if (!areaFinite) {
    if (!centreFinite) return [0, 0, 0, 0]
    const cLon = clampLon(centre[0])
    const cLat = clampLat(centre[1])
    if (typeof halfM !== 'number' || !Number.isFinite(halfM) || halfM <= 0) {
      return [cLon, cLat, cLon, cLat]
    }
    const dLon = halfM / mPerDegLon(cLat)
    const dLat = halfM / M_PER_DEG_LAT
    return [clampLon(cLon - dLon), clampLat(cLat - dLat), clampLon(cLon + dLon), clampLat(cLat + dLat)]
  }

  const aWest = clampLon(Math.min(area[0], area[2]))
  const aEast = clampLon(Math.max(area[0], area[2]))
  const aSouth = clampLat(Math.min(area[1], area[3]))
  const aNorth = clampLat(Math.max(area[1], area[3]))

  if (!centreFinite || halfM === Infinity) {
    return [aWest, aSouth, aEast, aNorth]
  }

  const safeHalfM = typeof halfM === 'number' && Number.isFinite(halfM) && halfM > 0 ? halfM : 0
  const cLon = clampLon(centre[0])
  const cLat = clampLat(centre[1])
  const dLon = safeHalfM / mPerDegLon(cLat)
  const dLat = safeHalfM / M_PER_DEG_LAT

  let west = Math.max(aWest, clampLon(cLon - dLon))
  let east = Math.min(aEast, clampLon(cLon + dLon))
  if (west > east) {
    const midLon = Math.max(aWest, Math.min(aEast, cLon))
    west = midLon
    east = midLon
  }

  let south = Math.max(aSouth, clampLat(cLat - dLat))
  let north = Math.min(aNorth, clampLat(cLat + dLat))
  if (south > north) {
    const midLat = Math.max(aSouth, Math.min(aNorth, cLat))
    south = midLat
    north = midLat
  }

  return [west, south, east, north]
}

export const covers = (outer: Area, inner: Area) =>
  isValidArea(outer) &&
  isValidArea(inner) &&
  outer[0] <= inner[0] &&
  outer[1] <= inner[1] &&
  outer[2] >= inner[2] &&
  outer[3] >= inner[3]

// a rough box around the Netherlands: where asking 3DBAG can find anything. Parts of Belgium and Germany lie inside it and simply answer empty.
const NETHERLANDS: Area = [3.3, 50.7, 7.25, 53.6]
export const overlapsNetherlands = (area: Area) =>
  isValidArea(area) &&
  area[0] <= NETHERLANDS[2] &&
  area[2] >= NETHERLANDS[0] &&
  area[1] <= NETHERLANDS[3] &&
  area[3] >= NETHERLANDS[1]

/**
 * Adds newly loaded shapes to `known` (shapes already known keep their identity) and drops the least recently seen
 * past `limit`, so panning around does not grow the map without end. Returns everything now known.
 */
export function mergeShapes(known: Map<string, BuildingShape>, found: BuildingShape[], limit: number): BuildingShape[] {
  if (Array.isArray(found)) {
    for (const shape of found) {
      if (!shape || typeof shape.id !== 'string' || shape.id.length === 0) continue
      const have = known.get(shape.id)
      known.delete(shape.id)
      known.set(shape.id, have ?? shape)
    }
  }
  const maxItems =
    limit === Infinity
      ? Infinity
      : typeof limit === 'number' && Number.isFinite(limit)
        ? Math.max(0, Math.trunc(limit))
        : 0
  for (const id of known.keys()) {
    if (known.size <= maxItems) break
    known.delete(id)
  }
  return [...known.values()]
}

function boxOf(building: Building, at: LonLat): BuildingShape {
  const floors =
    typeof building.num_floors === 'number' && Number.isFinite(building.num_floors) && building.num_floors >= 1
      ? building.num_floors
      : 1
  const floorArea =
    typeof building.floor_area_m2 === 'number' && Number.isFinite(building.floor_area_m2) && building.floor_area_m2 > 0
      ? building.floor_area_m2
      : 0
  const half = Math.sqrt(Math.max(floorArea / floors, 25)) / 2
  const dx = half / mPerDegLon(at[1])
  const dy = half / M_PER_DEG_LAT
  const ring: LonLat[] = [
    [clampLon(at[0] - dx), clampLat(at[1] - dy)],
    [clampLon(at[0] + dx), clampLat(at[1] - dy)],
    [clampLon(at[0] + dx), clampLat(at[1] + dy)],
    [clampLon(at[0] - dx), clampLat(at[1] + dy)],
    [clampLon(at[0] - dx), clampLat(at[1] - dy)],
  ]
  const height =
    typeof building.height_m === 'number' && Number.isFinite(building.height_m) && building.height_m > 0
      ? building.height_m
      : floors * STOREY_M
  return { id: `box-${building.id}`, parts: [{ polygon: [ring], height }], centre: at }
}

/**
 * Gives every building with a saved point its shape. A point saved by placing the building on the map is a shape's
 * centre; a typed-in one lies inside the building or just beside it. A building that matches nothing gets a box at
 * its point. No two buildings share a shape, and a building without a point is left out.
 */
export function placeBuildings(buildings: Building[], shapes: BuildingShape[]): PlacedBuilding[] {
  if (!Array.isArray(buildings)) return []
  const validShapes = Array.isArray(shapes)
    ? shapes.filter((shape) => shape && Array.isArray(shape.parts) && shape.parts.length > 0 && isFiniteLonLat(shape.centre))
    : []
  const taken = new Set<BuildingShape>()
  return buildings.flatMap((building): PlacedBuilding[] => {
    const at = pointOf(building)
    if (!at) return []
    const free = validShapes.filter((shape) => !taken.has(shape))
    const nearest = free.reduce<BuildingShape | undefined>((best, shape) => (!best || metresBetween(shape.centre, at) < metresBetween(best.centre, at) ? shape : best), undefined)
    const gap = nearest ? metresBetween(nearest.centre, at) : Infinity
    const shape =
      (gap < 1 ? nearest : undefined) ??
      free.find((candidate) => candidate.parts.some((part) => Array.isArray(part?.polygon?.[0]) && inside(at, part.polygon[0]))) ??
      (gap < SNAP_M ? nearest : undefined)
    if (!shape) return [{ building, shape: boxOf(building, at), boxed: true }]
    taken.add(shape)
    return [{ building, shape, boxed: false }]
  })
}
