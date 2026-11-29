import { areaAround, shapesFrom, type BuildingShape, type LonLat } from '@/lib/building-shapes'

// The map view's two outside services. Neither takes a key or the user's token.

/** Base map styles from OpenFreeMap (OpenStreetMap data), one per theme. */
export const BASE_MAP_STYLES = {
  light: 'https://tiles.openfreemap.org/styles/positron',
  dark: 'https://tiles.openfreemap.org/styles/dark',
} as const

// 3DBAG: every registered building in the Netherlands with a measured height, CC BY 4.0.
const BAG3D = 'https://data.3dbag.nl/api/BAG3D/wfs'
// shortcut: one request, at most this many shapes; load by map tile instead once a site spans more than about 1.5 km
const MAX_SHAPES = 3000

/** The registered buildings around `points`, with a margin so the site has its surroundings. */
export async function fetchBuildingShapes(points: LonLat[], signal?: AbortSignal): Promise<BuildingShape[]> {
  if (points.length === 0) return []
  const bbox = areaAround(points).map((n) => n.toFixed(5)).join(',')
  const response = await fetch(`${BAG3D}?service=WFS&version=2.0.0&request=GetFeature&typeNames=BAG3D:lod12&srsName=EPSG:4326&outputFormat=application/json&count=${MAX_SHAPES}&bbox=${bbox},EPSG:4326`, { signal })
  if (!response.ok) throw new Error(`3DBAG answered ${response.status}`)
  return shapesFrom(await response.json())
}
