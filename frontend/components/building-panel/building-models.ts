/**
 * Model catalogue for the building preview: Kenney City Kits (CC0).
 * Assets and licence: public/models/buildings/LICENSE.txt. The other energy
 * assets (PV, battery, heat pump, EV charger, pylon) are procedural: site-props.tsx.
 */

const BASE = '/models/buildings'

type BuildingModelKit = 'suburban' | 'commercial' | 'industrial'

export interface BuildingModel {
  kit: BuildingModelKit
  file: string
  /** Yaw applied so the model's most telling side faces the camera. */
  rotationY?: number
}

export interface BuildingModelQuery {
  buildingType?: string | null
  floors?: number | null
}

export function modelUrl({ kit, file }: BuildingModel): string {
  return `${BASE}/${kit}/${file}.glb`
}

/** Static render of a model, shown when WebGL is unavailable. */
export function modelPreviewUrl({ kit, file }: BuildingModel): string {
  return `${BASE}/previews/${kit}-${file}.png`
}

const model = (kit: BuildingModelKit, file: string, rotationY?: number): BuildingModel => ({ kit, file, rotationY })

// Kit fronts (doors, shop windows) face -Z; a half turn shows them to the camera.
const FRONT = Math.PI

const HOUSE = model('suburban', 'building-type-e', FRONT)
const SCHOOL = model('commercial', 'building-e', FRONT)
const SHOP = model('commercial', 'building-k', FRONT)
const OFFICE = model('commercial', 'building-n', FRONT)
const TOWER = model('commercial', 'building-skyscraper-c', FRONT)
const WAREHOUSE = model('industrial', 'building-s', FRONT)
const FACTORY = model('industrial', 'building-r', FRONT)

/** Blocks ordered by storeys; the first whose floor count covers the building wins. */
const BLOCKS_BY_FLOORS: readonly [maxFloors: number, model: BuildingModel][] = [
  [2, model('commercial', 'building-c', FRONT)],
  [3, model('commercial', 'building-a', FRONT)],
  [5, model('commercial', 'building-l', FRONT)],
  [7, model('commercial', 'building-m', FRONT)],
  [Infinity, TOWER],
]

function blockFor(floors: number): BuildingModel {
  return BLOCKS_BY_FLOORS.find(([max]) => floors <= max)![1]
}

/** Picks the kit model that best matches the building type and storeys. */
export function pickBuildingModel({ buildingType, floors }: BuildingModelQuery): BuildingModel {
  const storeys = Math.max(1, Math.round(floors ?? 1))
  switch ((buildingType ?? '').toUpperCase()) {
    case 'RESIDENTIAL':
      return storeys <= 2 ? HOUSE : blockFor(storeys)
    case 'SCHOOL':
      return storeys <= 2 ? SCHOOL : blockFor(storeys)
    case 'RETAIL':
      return storeys <= 3 ? SHOP : blockFor(storeys)
    case 'OFFICE':
      return storeys <= 3 ? blockFor(storeys) : storeys <= 6 ? OFFICE : TOWER
    case 'WAREHOUSE':
      return WAREHOUSE
    case 'PRODUCTION':
      return FACTORY
    default:
      return blockFor(storeys)
  }
}

/** Boiler tank, placed against the building wall; `scale` brings the kit units to building scale. */
export const BOILER_MODEL = { ...model('industrial', 'detail-tank', Math.PI / 2), scale: 0.75 }
