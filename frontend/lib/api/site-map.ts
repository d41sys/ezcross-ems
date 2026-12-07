import { shapesFrom, type Area, type BuildingShape } from '@/lib/building-shapes'

// The map view's outside services. None takes a key, and none is sent the user's token or cookies.

/** Base map styles from OpenFreeMap (OpenStreetMap data, worldwide), one per theme. */
export const BASE_MAP_STYLES = {
  light: 'https://tiles.openfreemap.org/styles/positron',
  dark: 'https://tiles.openfreemap.org/styles/dark',
} as const

// 3DBAG: every registered building in the Netherlands with a measured height, CC BY 4.0. Nothing outside the Netherlands.
const BAG3D = 'https://data.3dbag.nl/api/BAG3D/wfs'
/** Below this zoom a view is too wide to ask 3DBAG for it. */
export const BAG3D_MIN_ZOOM = 15
/** One request never reaches further than this from the centre of the view, however far the camera sees. */
export const BAG3D_RADIUS_M = 600
/** One request returns at most this many building parts; a full answer means more stand there. */
export const BAG3D_MAX_PARTS = 4000

export interface BuildingShapesAnswer {
  shapes: BuildingShape[]
  /** The answer was cut at `BAG3D_MAX_PARTS`: more buildings stand in the area than were returned. */
  truncated: boolean
}

function isValidArea(area: unknown): area is Area {
  if (!Array.isArray(area) || area.length !== 4) return false
  const [west, south, east, north] = area
  return (
    typeof west === 'number' &&
    typeof south === 'number' &&
    typeof east === 'number' &&
    typeof north === 'number' &&
    Number.isFinite(west) &&
    Number.isFinite(south) &&
    Number.isFinite(east) &&
    Number.isFinite(north) &&
    west >= -180 &&
    east <= 180 &&
    south >= -90 &&
    north <= 90 &&
    west <= east &&
    south <= north
  )
}

/** The registered buildings inside `area`. */
export async function fetchBuildingShapes(area: Area, signal?: AbortSignal): Promise<BuildingShapesAnswer> {
  if (!isValidArea(area)) {
    throw new RangeError('area must be a finite [west, south, east, north] WGS84 bounding box')
  }
  const bbox = area.map((n) => encodeURIComponent(n.toFixed(5))).join(',')
  const response = await fetch(`${BAG3D}?service=WFS&version=2.0.0&request=GetFeature&typeNames=BAG3D:lod12&srsName=EPSG:4326&outputFormat=application/json&count=${BAG3D_MAX_PARTS}&bbox=${bbox},EPSG:4326`, { signal, credentials: 'omit' })
  if (!response.ok) throw new Error(`3DBAG answered ${response.status}`)
  const collection: unknown = await response.json()
  const parts = collection && typeof collection === 'object' && 'features' in collection && Array.isArray(collection.features) ? collection.features.length : 0
  return { shapes: shapesFrom(collection), truncated: parts >= BAG3D_MAX_PARTS }
}

// Nominatim, the OpenStreetMap geocoder. Its usage policy allows a search a person asked for, not as-you-type queries.
const GEOCODER = 'https://nominatim.openstreetmap.org/search'
const REVERSE_GEOCODER = 'https://nominatim.openstreetmap.org/reverse'
const MAX_REVERSE_CACHE_SIZE = 500

const reverseCache = new Map<string, string | null>()

/** Format a Nominatim reverse-geocode payload into a concise street + postal/city address. */
export function addressFromReverse(answer: unknown): string | null {
  if (!answer || typeof answer !== 'object' || Array.isArray(answer)) return null
  const record = answer as { display_name?: unknown; address?: unknown }
  const addr = record.address
  if (addr && typeof addr === 'object' && !Array.isArray(addr)) {
    const addrRecord = addr as Record<string, unknown>
    const str = (key: string) =>
      Object.prototype.hasOwnProperty.call(addrRecord, key) && typeof addrRecord[key] === 'string'
        ? (addrRecord[key] as string).trim()
        : ''
    const road = str('road') || str('pedestrian') || str('footway') || str('neighbourhood') || str('suburb')
    const house = str('house_number')
    const street = [road, house].filter(Boolean).join(' ')
    const postcode = str('postcode')
    const city = str('city') || str('town') || str('village') || str('municipality') || str('county')
    const locality = [postcode, city].filter(Boolean).join(' ')
    const combined = [street, locality].filter(Boolean).join(', ')
    if (combined) return combined
  }
  return typeof record.display_name === 'string' && record.display_name.trim()
    ? record.display_name.split(',').slice(0, 3).map((part) => part.trim()).filter(Boolean).join(', ')
    : null
}

/** Resolve a human-readable street address from WGS84 map coordinates (cached per rounded coordinate). */
export async function reverseGeocode(latitude: number, longitude: number, signal?: AbortSignal): Promise<string | null> {
  if (
    typeof latitude !== 'number' ||
    typeof longitude !== 'number' ||
    !Number.isFinite(latitude) ||
    !Number.isFinite(longitude) ||
    Math.abs(latitude) > 90 ||
    Math.abs(longitude) > 180
  ) {
    return null
  }
  const normLat = latitude === 0 ? 0 : latitude
  const normLon = longitude === 0 ? 0 : longitude
  const key = `${normLat.toFixed(5)},${normLon.toFixed(5)}`
  if (reverseCache.has(key)) return reverseCache.get(key) ?? null
  const params = new URLSearchParams({
    lat: String(normLat),
    lon: String(normLon),
    format: 'jsonv2',
    zoom: '18',
    addressdetails: '1',
  })
  const response = await fetch(`${REVERSE_GEOCODER}?${params}`, { signal, credentials: 'omit' })
  if (!response.ok) return null
  let payload: unknown
  try {
    payload = await response.json()
  } catch {
    return null
  }
  const formatted = addressFromReverse(payload)
  if (reverseCache.size >= MAX_REVERSE_CACHE_SIZE) {
    const oldestKey = reverseCache.keys().next().value
    if (oldestKey !== undefined) reverseCache.delete(oldestKey)
  }
  reverseCache.set(key, formatted)
  return formatted
}

export interface Place {
  /** Stable within one answer. */
  id: string
  name: string
  latitude: number
  longitude: number
  /** West, south, east, north of the place, when the geocoder knows it. */
  bounds: Area | null
}

const toFiniteNumber = (value: unknown): number => {
  if (typeof value === 'number') return Number.isFinite(value) ? value : NaN
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (trimmed.length === 0) return NaN
    const parsed = Number(trimmed)
    return Number.isFinite(parsed) ? parsed : NaN
  }
  return NaN
}

/** A Nominatim answer as places. Anything without a usable position is left out. */
export function placesFrom(answer: unknown): Place[] {
  if (!Array.isArray(answer)) throw new Error('The place search answered something unexpected')
  return answer.flatMap((row): Place[] => {
    if (!row || typeof row !== 'object') return []
    const record = row as Record<string, unknown>
    const latitude = toFiniteNumber(record.lat)
    const longitude = toFiniteNumber(record.lon)
    const displayName = typeof record.display_name === 'string' ? record.display_name.trim() : ''
    if (!displayName || !Number.isFinite(latitude) || !Number.isFinite(longitude) || Math.abs(latitude) > 90 || Math.abs(longitude) > 180) return []
    // Nominatim's own order: south, north, west, east
    const [south, north, west, east] =
      Array.isArray(record.boundingbox) && record.boundingbox.length >= 4
        ? record.boundingbox.slice(0, 4).map(toFiniteNumber)
        : []
    const bounds: Area | null =
      [west, south, east, north].every(Number.isFinite) &&
      west >= -180 &&
      east <= 180 &&
      south >= -90 &&
      north <= 90 &&
      west <= east &&
      south <= north
        ? [west, south, east, north]
        : null
    const osmType = typeof record.osm_type === 'string' ? record.osm_type : ''
    const rawId = record.osm_id ?? record.place_id ?? displayName
    return [{ id: `${osmType}${String(rawId)}`, name: displayName, latitude, longitude, bounds }]
  })
}

/** Addresses and places matching what the user typed, best first. */
export async function searchPlaces(query: string, signal?: AbortSignal): Promise<Place[]> {
  const trimmed = typeof query === 'string' ? query.trim() : ''
  if (!trimmed) return []
  const params = new URLSearchParams({ q: trimmed, format: 'jsonv2', limit: '6' })
  const response = await fetch(`${GEOCODER}?${params}`, { signal, credentials: 'omit' })
  if (!response.ok) throw new Error(`The place search answered ${response.status}`)
  return placesFrom(await response.json())
}
