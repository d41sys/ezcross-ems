'use client'

import 'maplibre-gl/dist/maplibre-gl.css'
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties, type FormEvent } from 'react'
import maplibregl, { type Map as BaseMap, type MapMouseEvent } from 'maplibre-gl'
import { PolygonLayer } from '@deck.gl/layers'
import { MapLibreOverlay } from '@deck.gl/maplibre'
import { MapPin } from '@/components/ui/solar-icons'
import {
  Button,
  DropdownMenuItem,
  FitCanvasIcon,
  Input,
  MinusWorkbenchIcon,
  MoreDotsIcon,
  PlusWorkbenchIcon,
  SearchWorkbenchIcon,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { BASE_MAP_STYLES, BAG3D_MIN_ZOOM, BAG3D_RADIUS_M, fetchBuildingShapes, searchPlaces, type Asset, type Building, type LEC, type Place } from '@/lib/api'
import { clampArea, containsPoint, covers, mergeShapes, osmShapeFrom, overlapsNetherlands, pickBuildingPart, placeBuildings, pointOf, type Area, type BuildingShape, type LonLat, type PlacedBuilding } from '@/lib/building-shapes'
import { LEC_HIGHLIGHT_COLORS } from './flow-constants'
import { FloatingMenu } from './floating-menu'

export interface SiteMapViewProps {
  buildings: Building[]
  assets: Asset[]
  lecs: LEC[]
  /** Where the map opens while no building has a location: the environment's own point. */
  centre: { latitude: number | null; longitude: number | null } | null
  selectedNodeId: string | null
  onNodeSelect: (nodeId: string) => void
  /** Saves the point of the registered building the user picked for one of the site's buildings. */
  onPlaceBuilding: (buildingId: number, latitude: number, longitude: number) => void
  /** Adds the mapped footprint to this environment and opens its configuration. */
  onCreateBuilding?: (location: { latitude: number; longitude: number }) => Promise<void>
  /** A right-click on a building, or the keyboard alternative: the node id (`building-<id>`) and where to anchor its menu, in viewport (client) coordinates. */
  onNodeContextMenu?: (nodeId: string, position: { x: number; y: number }) => void
  /** The existing editor toolbar owns the compact search toggle. */
  searchOpen?: boolean
  onSearchClose?: () => void
  /** Pixel width occupied by an open right-hand inspector panel so bottom overlays and zoom controls stay clear. */
  rightInsetPx?: number
  className?: string
}

type Rgb = [number, number, number]
type CityPart = BuildingShape['parts'][number] & { shape: BuildingShape }
type SitePart = BuildingShape['parts'][number] & { placed: PlacedBuilding }

const CAMERA = { pitch: 52, bearing: -24 }
const NAME_ALL_UP_TO = 10
const UNPLACED_SHOWN = 3
const MATT = { ambient: 0.62, diffuse: 0.6, shininess: 0, specularColor: [0, 0, 0] as Rgb }
/** Where the camera opens while the site has no saved location. It says nothing about where the site is, or where there is data. */
const EINDHOVEN: LonLat = [5.4697, 51.4416]
const MAX_KNOWN_SHAPES = 8000
const MOVE_DEBOUNCE_MS = 350
const PLACE_ZOOM = 17.5
const OSM_BUILDINGS = 'osm-buildings-3d'
const ASSET_DOTS = [
  { type: 'SOLAR_PV', name: 'solar', colour: 'var(--accent-solar)' },
  { type: 'BATTERY', name: 'battery', colour: 'var(--node-bess)' },
  { type: 'HEAT_PUMP', name: 'heat pump', colour: 'var(--node-heat-pump)' },
]
const BAR = 'rounded-[var(--radius-md)] border border-[var(--border-default)] bg-[var(--surface-bg)]'

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** What the detailed (3DBAG) buildings cover where the camera is now. */
type Coverage = { kind: 'idle' } | { kind: 'far' } | { kind: 'detailed'; count: number; truncated: boolean } | { kind: 'osm'; why: 'outside' | 'empty' } | { kind: 'error' }
interface SearchState {
  asked: string
  status: 'loading' | 'done' | 'error'
  /** Saved buildings of this site whose name matches, found without any outside service. */
  saved: Place[]
  found: Place[]
}

function coverageNote(coverage: Coverage, loading: boolean): string | null {
  if (loading) return 'Loading detailed buildings (3DBAG)…'
  switch (coverage.kind) {
    case 'idle':
      return null
    case 'far':
      return 'Zoom in to load detailed buildings in the Netherlands (3DBAG).'
    case 'detailed':
      return coverage.truncated ? `3DBAG: the first ${coverage.count} buildings are shown. Zoom in for the rest.` : `3DBAG: ${plural(coverage.count, 'detailed building', 'detailed buildings')}.`
    case 'osm':
      return `${coverage.why === 'outside' ? 'Outside the Netherlands, where 3DBAG has no data.' : 'No 3DBAG buildings here.'} OpenStreetMap buildings are shown where they are mapped.`
    case 'error':
      return 'Detailed buildings could not be loaded. OpenStreetMap buildings are shown, and your buildings without a loaded outline are drawn as boxes.'
  }
}

// the theme as the page has it now; next-themes sets the class after this component's effects would run
const watchTheme = (changed: () => void) => {
  const observer = new MutationObserver(changed)
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
  return () => observer.disconnect()
}
const isDark = () => document.documentElement.classList.contains('dark')

/** The app's colour tokens as numbers, since the map cannot read CSS variables. A strength under 1 washes the colour into the surface. */
function readPalette(host: HTMLElement) {
  const probe = host.appendChild(document.createElement('i'))
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  const resolved = (colour: string) => {
    probe.style.color = colour
    return getComputedStyle(probe).color
  }
  const surface = resolved('var(--surface-bg)')
  const buildingSurface = resolved('var(--graphite-50)')
  const mix = (colour: string, strength = 1, base = surface): Rgb => {
    if (!ctx) return [128, 128, 128]
    ctx.globalAlpha = 1
    ctx.fillStyle = base
    ctx.fillRect(0, 0, 1, 1)
    ctx.globalAlpha = strength
    ctx.fillStyle = resolved(colour)
    ctx.fillRect(0, 0, 1, 1)
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data
    return [r, g, b]
  }
  const palette = {
    city: mix('var(--surface-bg)'),
    cityEdge: mix('var(--text-default)', 0.32),
    edge: mix('var(--text-default)', 0.85),
    noCommunity: mix('var(--text-default)', 0.16, buildingSurface),
    selected: mix('var(--interactive-primary-bg)', 0.4, buildingSurface),
    outline: mix('var(--interactive-primary-bg)'),
    pick: mix('var(--interactive-primary-bg)', 0.45, buildingSurface),
    communities: LEC_HIGHLIGHT_COLORS.map((colour) => mix(colour, 0.32, buildingSurface)),
  }
  probe.remove()
  return palette
}

/** The site where it stands: a tilted street map with the site's buildings raised and coloured by community. */
export function SiteMapView({ buildings, assets, lecs, centre, selectedNodeId, onNodeSelect, onPlaceBuilding, onNodeContextMenu, onCreateBuilding, searchOpen = false, onSearchClose, rightInsetPx = 0, className }: SiteMapViewProps) {
  const host = useRef<HTMLDivElement>(null)
  const fitted = useRef('')
  const dark = useSyncExternalStore(watchTheme, isDark, () => false)
  const [view, setView] = useState<{ map: BaseMap; overlay: MapLibreOverlay } | null>(null)
  const [, setCameraMoves] = useState(0) // the name pills follow the camera
  const known = useRef(new Map<string, BuildingShape>())
  const loaded = useRef<Area | null>(null) // what the last complete 3DBAG answer covered
  const detailedRef = useRef(false)
  const searching = useRef<AbortController | null>(null)
  const lastSearchAt = useRef(0)
  const [shapes, setShapes] = useState<BuildingShape[]>([])
  const [coverage, setCoverage] = useState<Coverage>({ kind: 'idle' })
  const [loading, setLoading] = useState(false)
  const [placingId, setPlacingId] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const [addError, setAddError] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [search, setSearch] = useState<SearchState | null>(null)
  const [candidate, setCandidate] = useState<BuildingShape | null>(null)
  const [candidateMenu, setCandidateMenu] = useState<{ x: number; y: number } | null>(null)
  const candidateParts = useMemo(() => candidate?.parts.map((part): CityPart => ({ ...part, shape: candidate })) ?? [], [candidate])
  const placed = useMemo(() => placeBuildings(buildings, shapes), [buildings, shapes])
  const cityParts = useMemo(() => {
    const ours = new Set(placed.map((p) => p.shape))
    return shapes.filter((shape) => !ours.has(shape)).flatMap((shape) => shape.parts.map((part): CityPart => ({ ...part, shape })))
  }, [placed, shapes])
  const siteParts = useMemo(() => placed.flatMap((p) => p.shape.parts.map((part): SitePart => ({ ...part, placed: p }))), [placed])
  const unplaced = buildings.filter((b) => !pointOf(b))
  const selectedId = selectedNodeId?.startsWith('building-') ? Number(selectedNodeId.slice('building-'.length)) : null
  const selected = buildings.find((b) => b.id === selectedId)
  const placing = buildings.find((b) => b.id === placingId)

  const points = useMemo(() => buildings.map(pointOf).filter((p): p is LonLat => p !== null), [buildings])
  const home = points[0] ?? pointOf(centre)
  // the map is made once, where the site is, or on the default view when it has no location yet
  const [start] = useState<LonLat>(() => home ?? EINDHOVEN)
  const homed = useRef(home !== null)
  const detailed = coverage.kind === 'detailed'

  // detailed buildings follow the camera: a moved view asks 3DBAG for what it now shows, once it has settled
  useEffect(() => {
    if (!view) return
    const { map } = view
    let timer: ReturnType<typeof setTimeout> | undefined
    let request: AbortController | undefined
    const load = () => {
      request?.abort()
      if (map.getZoom() < BAG3D_MIN_ZOOM) {
        loaded.current = null
        setLoading(false)
        setCoverage({ kind: 'far' })
        return
      }
      const bounds = map.getBounds()
      const centre = map.getCenter()
      const area = clampArea([bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()], [centre.lng, centre.lat], BAG3D_RADIUS_M)
      if (!overlapsNetherlands(area)) {
        loaded.current = null
        setLoading(false)
        setCoverage({ kind: 'osm', why: 'outside' })
        return
      }
      if (loaded.current && covers(loaded.current, area)) {
        setLoading(false)
        return
      }
      request = new AbortController()
      const { signal } = request
      setLoading(true)
      fetchBuildingShapes(area, signal)
        .then(({ shapes: found, truncated }) => {
          setShapes(mergeShapes(known.current, found, MAX_KNOWN_SHAPES))
          loaded.current = truncated ? null : area
          setCoverage(found.length > 0 ? { kind: 'detailed', count: found.length, truncated } : { kind: 'osm', why: 'empty' })
          setLoading(false)
        })
        .catch(() => {
          if (signal.aborted) return
          loaded.current = null
          setCoverage({ kind: 'error' })
          setLoading(false)
        })
    }
    const onMoveEnd = () => {
      clearTimeout(timer)
      timer = setTimeout(load, MOVE_DEBOUNCE_MS)
    }
    map.on('moveend', onMoveEnd)
    load()
    return () => {
      clearTimeout(timer)
      request?.abort()
      map.off('moveend', onMoveEnd)
    }
  }, [view])

  useEffect(() => {
    const container = host.current
    if (!container) return
    const map = new maplibregl.Map({ container, style: isDark() ? BASE_MAP_STYLES.dark : BASE_MAP_STYLES.light, center: start, zoom: 16.5, ...CAMERA, attributionControl: false })
    map.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: '<a href="https://3dbag.nl" target="_blank" rel="noreferrer">3DBAG</a>' }), 'bottom-right')
    // Keep deck's picking buffer separate from the base map's 3D depth/color state.
    const overlay = new MapLibreOverlay({ layers: [] })
    map.addControl(overlay)
    // Anywhere on earth the base map's own buildings are raised to their mapped height; the flat outlines would show through
    // the extrusions and the shapes drawn here. A theme change replaces the style, and this puts the extrusions back.
    map.on('styledata', () => {
      for (const layer of map.getStyle().layers) {
        if ('source-layer' in layer && layer['source-layer'] === 'building' && layer.type === 'fill' && map.getLayoutProperty(layer.id, 'visibility') !== 'none') map.setLayoutProperty(layer.id, 'visibility', 'none')
      }
      if (!map.getSource('openmaptiles') || map.getLayer(OSM_BUILDINGS)) return
      map.addLayer(
        {
          id: OSM_BUILDINGS,
          type: 'fill-extrusion',
          source: 'openmaptiles',
          'source-layer': 'building',
          minzoom: 14,
          layout: { visibility: detailedRef.current ? 'none' : 'visible' },
          paint: {
            'fill-extrusion-color': `rgb(${readPalette(container).city.join(',')})`,
            'fill-extrusion-height': ['coalesce', ['get', 'render_height'], 0],
            'fill-extrusion-base': ['coalesce', ['get', 'render_min_height'], 0],
            'fill-extrusion-opacity': 0.92,
          },
        },
        map.getStyle().layers.find((layer) => layer.type === 'symbol')?.id,
      )
    })
    map.on('move', () => setCameraMoves((n) => n + 1))
    map.once('load', () => {
      // Collapse MapLibre's compact attribution pill on load so it stays out of the way of bottom overlays until clicked.
      container.querySelector('.maplibregl-ctrl-attrib.maplibregl-compact-show')?.classList.remove('maplibregl-compact-show')
      setView({ map, overlay })
    })
    return () => {
      setView(null)
      map.remove()
    }
  }, [start])

  useEffect(() => {
    view?.map.setStyle(dark ? BASE_MAP_STYLES.dark : BASE_MAP_STYLES.light)
  }, [view, dark])

  // where 3DBAG has the buildings, its shapes are drawn instead of the base map's extrusions
  useEffect(() => {
    detailedRef.current = detailed
    if (view?.map.getLayer(OSM_BUILDINGS)) view.map.setLayoutProperty(OSM_BUILDINGS, 'visibility', detailed ? 'none' : 'visible')
  }, [view, detailed])

  useEffect(() => () => searching.current?.abort(), [])

  const osmAt = useCallback((x: number, y: number) => {
    if (!view?.map.getLayer(OSM_BUILDINGS)) return null
    const feature = view.map.queryRenderedFeatures([x, y], { layers: [OSM_BUILDINGS] })[0]
    if (!feature) return null
    const shape = osmShapeFrom(feature)
    if (!shape || shape.parts.length === 1) return shape
    const { map } = view
    const ground = map.unproject([x, y])
    const camera = map.unproject(map.transform.getCameraPoint())
    const from = maplibregl.MercatorCoordinate.fromLngLat(ground)
    const cameraPoint = maplibregl.MercatorCoordinate.fromLngLat(camera)
    const cameraHeight = map.transform.cameraToCenterDistance * Math.cos(map.transform.pitchInRadians) / map.transform.worldSize
    const height = maplibregl.MercatorCoordinate.fromLngLat(ground, shape.parts[0].height).z
    const t = Math.min(height / cameraHeight, 1)
    const roof = new maplibregl.MercatorCoordinate(from.x + (cameraPoint.x - from.x) * t, from.y + (cameraPoint.y - from.y) * t).toLngLat()
    return pickBuildingPart(shape, [ground.lng, ground.lat], [roof.lng, roof.lat])
  }, [view])

  const createCandidate = async () => {
    if (!candidate || !onCreateBuilding || adding) return
    setAdding(true)
    setCandidateMenu(null)
    setAddError(null)
    try {
      await onCreateBuilding({ latitude: candidate.centre[1], longitude: candidate.centre[0] })
      setShapes(mergeShapes(known.current, [candidate], MAX_KNOWN_SHAPES))
      setCandidate(null)
    } catch (error) {
      setAddError(error instanceof Error ? error.message : 'Something went wrong.')
    } finally {
      setAdding(false)
    }
  }

  // a press on the map puts the search results away
  useEffect(() => {
    const el = host.current
    if (!el) return
    const close = () => {
      searching.current?.abort()
      setSearch(null)
      onSearchClose?.()
      setCandidateMenu(null)
    }
    el.addEventListener('pointerdown', close)
    return () => el.removeEventListener('pointerdown', close)
  }, [view, onSearchClose])

  // Escape cancels a footprint selection or building move without creating anything.
  const picking = placingId !== null
  useEffect(() => {
    if (!picking && !candidate) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setPlacingId(null)
        setCandidate(null)
        setCandidateMenu(null)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [picking, candidate])

  // MapLibre normalizes macOS's mousedown context event to mouseup and suppresses right-drags.
  useEffect(() => {
    if (!view) return
    const onMenu = (event: MapMouseEvent) => {
      const e = event.originalEvent
      const x = event.point.x
      const y = event.point.y
      const hit = view.overlay.pickObject({ x, y, radius: 2 })?.object as CityPart | SitePart | undefined
      if (hit && 'placed' in hit) {
        setCandidate(null)
        onNodeContextMenu?.(`building-${hit.placed.building.id}`, { x: e.clientX, y: e.clientY })
        return
      }
      const shape = hit && 'shape' in hit ? hit.shape : osmAt(x, y)
      if (!shape) return
      const existing = buildings.find((building) => {
        const at = pointOf(building)
        return at && containsPoint(shape, at)
      })
      if (existing) {
        setCandidate(null)
        onNodeContextMenu?.(`building-${existing.id}`, { x: e.clientX, y: e.clientY })
      } else if (onCreateBuilding && !adding) {
        setCandidate(shape)
        setCandidateMenu({ x: e.clientX, y: e.clientY })
      }
    }
    view.map.on('contextmenu', onMenu)
    return () => { view.map.off('contextmenu', onMenu) }
  }, [view, onNodeContextMenu, onCreateBuilding, buildings, adding, osmAt])

  useEffect(() => {
    if (!view) return
    const onClick = (event: MapMouseEvent) => {
      const { x, y } = event.point
      const hit = view.overlay.pickObject({ x, y, radius: 2 })?.object as CityPart | SitePart | undefined
      const shape = hit && 'shape' in hit ? hit.shape : hit && 'placed' in hit ? hit.placed.shape : osmAt(x, y)
      if (placingId !== null) {
        const at = shape?.centre ?? (detailed ? null : [event.lngLat.lng, event.lngLat.lat] as LonLat)
        if (!at) return
        onPlaceBuilding(placingId, at[1], at[0])
        setPlacingId(null)
        return
      }
      setCandidateMenu(null)
      if (hit && 'placed' in hit) {
        setCandidate(null)
        onNodeSelect(`building-${hit.placed.building.id}`)
      } else {
        const existing = shape && buildings.find((building) => {
          const at = pointOf(building)
          return at && containsPoint(shape, at)
        })
        setCandidate(existing || !onCreateBuilding ? null : shape)
        onNodeSelect(existing ? `building-${existing.id}` : '')
      }
    }
    view.map.on('click', onClick)
    return () => { view.map.off('click', onClick) }
  }, [view, placingId, detailed, onPlaceBuilding, onNodeSelect, onCreateBuilding, osmAt, buildings])


  useEffect(() => {
    if (!view || !host.current) return
    const palette = readPalette(host.current)
    const colourOf = (part: SitePart): Rgb => {
      const { id } = part.placed.building
      if (id === selectedId) return palette.selected
      const community = lecs.findIndex((lec) => lec.building_ids.includes(id))
      return community < 0 ? palette.noCommunity : palette.communities[community % palette.communities.length]
    }
    view.overlay.setProps({
      getCursor: ({ isDragging, isHovering }) => (isDragging ? 'grabbing' : isHovering ? 'pointer' : picking ? 'crosshair' : 'grab'),
      layers: [
        new PolygonLayer<CityPart>({
          id: 'city',
          data: cityParts,
          visible: detailed,
          getPolygon: (part) => part.polygon,
          getElevation: (part) => part.height,
          extruded: true,
          wireframe: true,
          getFillColor: palette.city,
          getLineColor: palette.cityEdge,
          material: MATT,
          pickable: true,
          autoHighlight: picking,
          highlightColor: [...palette.pick, 255],
        }),
        new PolygonLayer<CityPart>({
          id: 'candidate',
          data: candidateParts,
          getPolygon: (part) => part.polygon,
          getElevation: (part) => part.height + 0.05,
          extruded: true,
          wireframe: true,
          getFillColor: palette.pick,
          getLineColor: palette.outline,
          material: MATT,
          pickable: true,
        }),
        new PolygonLayer<SitePart>({
          id: 'site',
          data: siteParts,
          getPolygon: (part) => part.polygon,
          getElevation: (part) => part.height,
          extruded: true,
          wireframe: true,
          getFillColor: colourOf,
          getLineColor: (part) => (part.placed.building.id === selectedId ? palette.outline : palette.edge),
          material: MATT,
          pickable: !picking,
          updateTriggers: { getFillColor: [selectedId, lecs, dark], getLineColor: [selectedId, dark] },
        }),
        // the selected building's roof, drawn as a wide line since wireframe edges are always one pixel
        new PolygonLayer<SitePart>({
          id: 'selected-roof',
          data: siteParts.filter((part) => part.placed.building.id === selectedId),
          getPolygon: (part) => part.polygon.map((ring) => ring.map(([lng, lat]) => [lng, lat, part.height + 0.1])),
          extruded: false,
          filled: false,
          stroked: true,
          getLineColor: palette.outline,
          getLineWidth: 3,
          lineWidthUnits: 'pixels',
          pickable: false,
          updateTriggers: { getPolygon: [selectedId], getLineColor: [dark] },
        }),
      ],
    })
  }, [view, cityParts, siteParts, candidateParts, selectedId, picking, detailed, lecs, dark])

  const fit = (animate: boolean) => {
    if (!view || placed.length === 0) return
    const bounds = new maplibregl.LngLatBounds()
    for (const p of placed) for (const part of p.shape.parts) for (const point of part.polygon[0]) bounds.extend(point)
    view.map.fitBounds(bounds, { padding: 140, maxZoom: 17.5, ...CAMERA, animate })
  }
  // frame the site when it opens and when a building joins or leaves the map, not on every edit
  const onMap = placed.map((p) => p.building.id).join(',')
  useEffect(() => {
    if (!view || !onMap || fitted.current === onMap) return
    fitted.current = onMap
    fit(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fit reads the latest shapes; refitting when they change would pull the camera away from the user
  }, [view, onMap])

  // a location that arrives after the map opened on the default view moves it there, unless buildings on the map are framing it
  useEffect(() => {
    if (!view || !home || homed.current) return
    homed.current = true
    if (placed.length === 0) view.map.jumpTo({ center: home })
  }, [view, home, placed.length])

  const runSearch = (e: FormEvent) => {
    e.preventDefault()
    const asked = text.trim()
    if (!asked) return
    // Nominatim permits user-submitted searches, at most one request per second.
    if (Date.now() - lastSearchAt.current < 1000) return
    lastSearchAt.current = Date.now()
    searching.current?.abort()
    const request = (searching.current = new AbortController())
    const lower = asked.toLocaleLowerCase()
    const saved = buildings.flatMap((b): Place[] => {
      const at = pointOf(b)
      return at && b.name.toLocaleLowerCase().includes(lower) ? [{ id: `saved-${b.id}`, name: b.name, longitude: at[0], latitude: at[1], bounds: null }] : []
    })
    setSearch({ asked, status: 'loading', saved, found: [] })
    searchPlaces(asked, request.signal)
      .then((found) => { if (!request.signal.aborted) setSearch({ asked, status: 'done', saved, found }) })
      .catch(() => {
        if (!request.signal.aborted) setSearch({ asked, status: 'error', saved, found: [] })
      })
  }

  const flyToPlace = (place: Place) => {
    if (!view) return
    searching.current?.abort()
    const frame = place.bounds && view.map.cameraForBounds([[place.bounds[0], place.bounds[1]], [place.bounds[2], place.bounds[3]]], { padding: 60, maxZoom: PLACE_ZOOM })
    view.map.flyTo({ center: frame?.center ?? [place.longitude, place.latitude], zoom: frame?.zoom ?? PLACE_ZOOM, ...CAMERA })
    setSearch(null)
    onSearchClose?.()
  }


  const note = coverageNote(coverage, loading)
  const matches = search ? [...search.saved, ...search.found] : []

  // a pill sits above its building's roof: the ground point, pushed up the screen by the height as the camera sees it
  const spotOf = (p: PlacedBuilding) => {
    if (!view) return null
    const { map } = view
    const ground = map.project(p.shape.centre)
    const metresPerPixel = (40075016.686 * Math.cos((map.getCenter().lat * Math.PI) / 180)) / (512 * 2 ** map.getZoom())
    const roof = Math.max(...p.shape.parts.map((part) => part.height))
    return { left: ground.x, top: ground.y - 8 - (roof / metresPerPixel) * Math.sin((map.getPitch() * Math.PI) / 180) }
  }
  const summary = `Map of the site: ${plural(placed.length, 'building', 'buildings')} on the map, ${plural(lecs.length, 'energy community', 'energy communities')}`

  // MapLibre's stylesheet is unlayered, so only `!` utilities win over it: the credit moves left of the zoom stack and takes the theme's colours
  const credit = '[&_.maplibregl-ctrl-bottom-right]:right-[calc(var(--map-right-inset,0px)+3rem)]! [&_.maplibregl-ctrl-attrib]:bg-[var(--surface-bg)]! [&_.maplibregl-ctrl-attrib]:text-[var(--text-muted)]! [&_.maplibregl-ctrl-attrib_a]:text-[var(--text-muted)]!'
  const insetStyle = { '--map-right-inset': `calc(var(--agent-w, 0px) + ${Math.max(rightInsetPx, 0)}px)` } as CSSProperties
  return (
    <div style={insetStyle} className={cn('relative size-full overflow-hidden bg-[var(--surface-subtle)]', credit, className)} role="group" aria-label={summary}>
      {/* MapLibre makes its container position: relative, so the size cannot come from inset-0 */}
      <div ref={host} className="size-full" />

      {/* Address search is revealed by the existing toolbar's search icon, not a persistent bar. */}
      {searchOpen && <div
        className="absolute top-14 left-[calc(var(--side-w,0px)+3.125rem)] z-30 flex w-[min(22rem,calc(100%-var(--side-w,0px)-4rem))] flex-col gap-1.5"
        onKeyDown={(e) => {
          if (e.key !== 'Escape') return
          searching.current?.abort()
          setSearch(null)
          onSearchClose?.()
          e.stopPropagation()
        }}
      >
          <form role="search" className={cn(BAR, 'flex min-w-0 flex-1 items-center gap-1 p-0.5 shadow-none')} onSubmit={runSearch}>
            <Input
              type="search"
              autoFocus
              inputSize="sm"
              aria-label="Search for an address or place"
              placeholder="Building name or full address"
              value={text}
              onChange={(e) => setText(e.target.value)}
              className="min-w-0 flex-1 border-0 bg-transparent focus-visible:ring-0"
            />
            <Button type="submit" variant="ghost" size="icon" aria-label="Search" loading={search?.status === 'loading'}>
              <SearchWorkbenchIcon aria-hidden="true" className="size-3.5" />
            </Button>
          </form>
        {search && (
          <div role="region" aria-label="Search results" aria-live="polite" className={cn(BAR, 'max-h-72 overflow-y-auto p-1 text-xs shadow-none')}>
            {matches.map((place) => (
              <Button key={place.id} variant="ghost" size="bare" className="h-auto w-full justify-start gap-2 rounded-md px-2 py-1.5 text-left text-xs whitespace-normal" disabled={!view} onClick={() => flyToPlace(place)}>
                <MapPin aria-hidden="true" className="size-3.5" />
                <span>
                  {place.name}
                  {place.id.startsWith('saved-') && <span className="block text-[var(--text-muted)]">Saved building of this site</span>}
                </span>
              </Button>
            ))}
            {search.status === 'loading' && <p className="px-2 py-1.5 text-[var(--text-muted)]">Searching…</p>}
            {search.status === 'error' && (
              <p role="alert" className="px-2 py-1.5">
                The place search could not be reached. Try again in a moment.
              </p>
            )}
            {search.status === 'done' && matches.length === 0 && <p className="px-2 py-1.5">No places found for “{search.asked}”. Try the full address with street, number and city.</p>}
            {search.status === 'done' && search.found.length > 0 && <p className="px-2 pb-0.5 pt-1 text-[var(--text-muted)]">Places from OpenStreetMap Nominatim</p>}
          </div>
        )}
      </div>}

      {candidate && candidateMenu && onCreateBuilding && (
        <FloatingMenu x={candidateMenu.x} y={candidateMenu.y} title="Map building" onClose={() => setCandidateMenu(null)}>
          <DropdownMenuItem disabled={adding} onClick={() => void createCandidate()}>
            <PlusWorkbenchIcon className="size-3.5" aria-hidden="true" />
            Add and configure
          </DropdownMenuItem>
        </FloatingMenu>
      )}

      {placed.map((p) => {
        const spot = spotOf(p)
        if (!spot) return null
        const { id, name } = p.building
        const on = id === selectedId
        const named = on || placed.length <= NAME_ALL_UP_TO
        const dots = ASSET_DOTS.filter((dot) => assets.some((asset) => asset.building_id === id && asset.asset_type === dot.type))
        return (
          <Button
            key={id}
            variant={on ? 'default' : 'outline'}
            size="bare"
            shape="pill"
            // every building keeps a button for the keyboard; past the naming limit it shows only while focused
            className={cn('absolute z-10 h-[22px] -translate-x-1/2 -translate-y-full gap-1.5 px-2.5 text-[11px] font-medium', !on && 'bg-[var(--surface-bg)]', !named && 'sr-only focus-visible:not-sr-only focus-visible:absolute')}
            style={spot}
            aria-pressed={on}
            aria-label={dots.length > 0 ? `${name}: ${dots.map((dot) => dot.name).join(', ')}` : name}
            onClick={() => onNodeSelect(`building-${id}`)}
            onContextMenu={(e) => {
              e.preventDefault()
              onNodeContextMenu?.(`building-${id}`, { x: e.clientX, y: e.clientY })
            }}
          >
            {name}
            {dots.map((dot) => (
              <span key={dot.type} aria-hidden="true" className="size-[7px] rounded-[2px]" style={{ background: dot.colour }} />
            ))}
          </Button>
        )
      })}

      {/* The notices and the zoom stack share the bottom row with the page's view switch and suggestions: beside them
          when there is room for both, on a line above them when there is not. */}
      <div className="@container pointer-events-none absolute right-[calc(var(--map-right-inset,0px)+0.625rem)] bottom-2.5 left-[calc(var(--side-w,0px)+0.625rem)] z-10 transition-[right] duration-150">
        <div className="flex items-end gap-2 pb-9 @min-[36rem]:pb-0 @min-[36rem]:pl-[16.375rem]">
          <div className="flex min-w-0 flex-1 flex-col items-end gap-1.5 text-[11px] text-[var(--text-default)]">
            {note && (
              <p role={coverage.kind === 'error' && !loading ? 'alert' : 'status'} className={cn(BAR, 'px-2.5 py-1 text-center')}>
                {note}
              </p>
            )}
            {addError && (
              <div role="alert" className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
                <span className="pl-2">The building could not be added: {addError}</span>
                <Button variant="ghost" size="sm" onClick={() => setAddError(null)}>
                  Dismiss
                </Button>
              </div>
            )}
            {adding ? (
              <p role="status" className={cn(BAR, 'px-2.5 py-1')}>Adding the building…</p>
            ) : candidate ? (
              <div className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
                <span className="px-2">Selected map building</span>
                <Button variant="ghost" size="icon" aria-label="Selected map building actions" aria-haspopup="menu" onClick={(event) => {
                  const box = event.currentTarget.getBoundingClientRect()
                  setCandidateMenu({ x: box.left, y: box.top })
                }}>
                  <MoreDotsIcon aria-hidden="true" className="size-3.5" />
                </Button>
              </div>
            ) : placing ? (
              <div role="status" className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
                <span className="px-2">{detailed ? `Click the building on the map that is ${placing.name}.` : `Click the spot on the map where ${placing.name} stands.`}</span>
                <Button variant="ghost" size="sm" onClick={() => setPlacingId(null)}>
                  Cancel
                </Button>
              </div>
            ) : selected ? (
              <div className={cn(BAR, 'pointer-events-auto flex max-w-full items-center gap-1 p-0.5')}>
                {!pointOf(selected) && <span className="pl-2">{selected.name} is not on the map yet.</span>}
                <Button
                  variant="ghost"
                  size="sm"
                  className="min-w-0 shrink"
                  disabled={!view}
                  onClick={() => {
                    setPlacingId(selected.id)
                  }}
                >
                  <MapPin aria-hidden="true" className="size-3.5" />
                  <span className="truncate">{pointOf(selected) ? `Move ${selected.name} on the map` : 'Place on the map'}</span>
                </Button>
                {onNodeContextMenu && (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`${selected.name} actions`}
                    aria-haspopup="menu"
                    onClick={(e) => {
                      const box = e.currentTarget.getBoundingClientRect()
                      onNodeContextMenu(`building-${selected.id}`, { x: box.left, y: box.top })
                    }}
                  >
                    <MoreDotsIcon aria-hidden="true" className="size-3.5" />
                  </Button>
                )}
              </div>
            ) : unplaced.length > 0 ? (
              <div className={cn(BAR, 'pointer-events-auto flex flex-wrap items-center gap-1 p-0.5')}>
                <span className="pl-2">Not on the map:</span>
                {unplaced.slice(0, UNPLACED_SHOWN).map((b) => (
                  <Button key={b.id} variant="ghost" size="sm" onClick={() => onNodeSelect(`building-${b.id}`)}>
                    {b.name}
                  </Button>
                ))}
                {unplaced.length > UNPLACED_SHOWN && <span className="px-2 text-[var(--text-muted)]">and {unplaced.length - UNPLACED_SHOWN} more</span>}
              </div>
            ) : !home ? (
              <p className={cn(BAR, 'px-2.5 py-1')}>Use Search in the toolbar to find an address, then right-click a mapped building to add and configure it.</p>
            ) : null}
          </div>

          <div role="group" aria-label="View controls" className={cn(BAR, 'pointer-events-auto flex shrink-0 flex-col overflow-hidden')}>
            <Button variant="ghost" size="icon" shape="square" className="size-7 rounded-none [&_svg]:size-3.5" aria-label="Zoom in" disabled={!view} onClick={() => view?.map.zoomIn()}>
              <PlusWorkbenchIcon aria-hidden="true" />
            </Button>
            <Button variant="ghost" size="icon" shape="square" className="size-7 rounded-none border-t border-(--border-subtle) [&_svg]:size-3.5" aria-label="Zoom out" disabled={!view} onClick={() => view?.map.zoomOut()}>
              <MinusWorkbenchIcon aria-hidden="true" />
            </Button>
            <Button variant="ghost" size="icon" shape="square" className="size-7 rounded-none border-t border-(--border-subtle) [&_svg]:size-3.5" aria-label="Fit view" disabled={!view} onClick={() => fit(true)}>
              <FitCanvasIcon aria-hidden="true" />
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}
