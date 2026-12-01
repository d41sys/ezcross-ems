'use client'

import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type FormEvent } from 'react'
import maplibregl, { type Map as BaseMap } from 'maplibre-gl'
import type { PickingInfo } from '@deck.gl/core'
import { PolygonLayer } from '@deck.gl/layers'
import { MapLibreOverlay } from '@deck.gl/maplibre'
import { Building2, EllipsisVertical, MapPin, Maximize, Minus, Plus, Search } from 'lucide-react'
import { Button, Input } from '@/components/ui'
import { cn } from '@/lib/utils'
import { BASE_MAP_STYLES, BAG3D_MIN_ZOOM, BAG3D_RADIUS_M, fetchBuildingShapes, searchPlaces, type Asset, type Building, type LEC, type Place } from '@/lib/api'
import { clampArea, covers, mergeShapes, overlapsNetherlands, placeBuildings, pointOf, type Area, type BuildingShape, type LonLat, type PlacedBuilding } from '@/lib/building-shapes'
import { LEC_HIGHLIGHT_COLORS } from './flow-constants'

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
  /** The user picked a spot for a new building on the map (a building outline's centre, or the clicked point). Resolves once it is saved; a rejection is shown on the map. */
  onCreateBuilding?: (location: { latitude: number; longitude: number }) => Promise<void>
  /** A right-click on a building, or the keyboard alternative: the node id (`building-<id>`) and where to anchor its menu, in viewport (client) coordinates. */
  onNodeContextMenu?: (nodeId: string, position: { x: number; y: number }) => void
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
export function SiteMapView({ buildings, assets, lecs, centre, selectedNodeId, onNodeSelect, onPlaceBuilding, onNodeContextMenu, onCreateBuilding, className }: SiteMapViewProps) {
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
  const [adding, setAdding] = useState<'picking' | 'saving' | null>(null)
  const [addError, setAddError] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [search, setSearch] = useState<SearchState | null>(null)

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
    const overlay = new MapLibreOverlay({ interleaved: true, layers: [] })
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
    map.once('load', () => setView({ map, overlay }))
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

  // a press on the map puts the search results away
  useEffect(() => {
    const el = host.current
    if (!el) return
    const close = () => {
      searching.current?.abort()
      setSearch(null)
    }
    el.addEventListener('pointerdown', close)
    return () => el.removeEventListener('pointerdown', close)
  }, [view])

  // Escape leaves placing wherever the focus is: the button that started it is gone by then
  const picking = placingId !== null || adding === 'picking'
  useEffect(() => {
    if (!picking) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setPlacingId(null)
        setAdding(null)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [picking])

  // a right-click on a building asks the page for its menu; the browser's own menu never opens over the map
  useEffect(() => {
    const el = host.current
    if (!view || !el) return
    let pressed: { x: number; y: number } | null = null
    const onDown = (e: PointerEvent) => {
      if (e.button === 2) pressed = { x: e.clientX, y: e.clientY }
    }
    const onMenu = (e: MouseEvent) => {
      e.preventDefault()
      const start = pressed
      pressed = null
      // a right-drag turns the camera; it is not a request for the menu
      if (!onNodeContextMenu || (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4)) return
      const box = el.getBoundingClientRect()
      const hit = view.overlay.pickObject({ x: e.clientX - box.left, y: e.clientY - box.top, radius: 2 })?.object as CityPart | SitePart | undefined
      if (hit && 'placed' in hit) onNodeContextMenu(`building-${hit.placed.building.id}`, { x: e.clientX, y: e.clientY })
    }
    el.addEventListener('pointerdown', onDown, true)
    el.addEventListener('contextmenu', onMenu)
    return () => {
      el.removeEventListener('pointerdown', onDown, true)
      el.removeEventListener('contextmenu', onMenu)
    }
  }, [view, onNodeContextMenu])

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

  useEffect(() => {
    if (!view || !host.current) return
    const { map } = view
    const palette = readPalette(host.current)
    const groundAt = (info: PickingInfo): LonLat => {
      const at = map.unproject([info.x, info.y])
      return [at.lng, at.lat]
    }
    const create = async (at: LonLat) => {
      setAdding('saving')
      setAddError(null)
      try {
        await onCreateBuilding?.({ latitude: at[1], longitude: at[0] })
      } catch (error) {
        setAddError(error instanceof Error ? error.message : 'Something went wrong.')
      } finally {
        setAdding(null)
      }
    }
    const colourOf = (part: SitePart): Rgb => {
      const { id } = part.placed.building
      if (id === selectedId) return palette.selected
      const community = lecs.findIndex((lec) => lec.building_ids.includes(id))
      return community < 0 ? palette.noCommunity : palette.communities[community % palette.communities.length]
    }
    view.overlay.setProps({
      getCursor: ({ isDragging, isHovering }) => (isDragging ? 'grabbing' : isHovering ? 'pointer' : picking ? 'crosshair' : 'grab'),
      onClick: (info: PickingInfo<CityPart | SitePart>) => {
        const hit = info.object
        if (!picking) {
          onNodeSelect(hit && 'placed' in hit ? `building-${hit.placed.building.id}` : '')
          return
        }
        const outline = hit && 'shape' in hit ? hit.shape.centre : null
        if (placingId !== null) {
          // a registered building is a precise target; the ground is only a target where there are no outlines to pick
          const at = outline ?? (detailed ? null : groundAt(info))
          if (!at) return
          onPlaceBuilding(placingId, at[1], at[0])
          setPlacingId(null)
          return
        }
        void create(outline ?? groundAt(info))
      },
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
          pickable: picking,
          autoHighlight: picking,
          highlightColor: [...palette.pick, 255],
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
  }, [view, cityParts, siteParts, selectedId, placingId, picking, detailed, lecs, dark, onNodeSelect, onPlaceBuilding, onCreateBuilding])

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
  }

  const startAdding = () => {
    setPlacingId(null)
    setAddError(null)
    setAdding('picking')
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
  const credit = '[&_.maplibregl-ctrl-bottom-right]:right-12! [&_.maplibregl-ctrl-attrib]:bg-[var(--surface-bg)]! [&_.maplibregl-ctrl-attrib]:text-[var(--text-muted)]! [&_.maplibregl-ctrl-attrib_a]:text-[var(--text-muted)]!'
  return (
    <div className={cn('relative size-full overflow-hidden bg-[var(--surface-subtle)]', credit, className)} role="group" aria-label={summary}>
      {/* MapLibre makes its container position: relative, so the size cannot come from inset-0 */}
      <div ref={host} className="size-full" />

      {/* the second row of the canvas, below the editor's tool strip */}
      <div
        className="absolute left-1/2 top-14 z-20 flex w-[min(36rem,calc(100%-1.5rem))] -translate-x-1/2 flex-col gap-1.5"
        onKeyDown={(e) => {
          if (e.key !== 'Escape' || !search) return
          searching.current?.abort()
          setSearch(null)
          e.stopPropagation()
        }}
      >
        <div className="flex items-center gap-1.5">
          <form role="search" className={cn(BAR, 'flex min-w-0 flex-1 items-center gap-1 p-0.5 shadow-sm')} onSubmit={runSearch}>
            <Input
              type="search"
              inputSize="sm"
              aria-label="Search for an address or place"
              placeholder="Search an address or place, e.g. Innova Building Eindhoven"
              value={text}
              onChange={(e) => setText(e.target.value)}
              className="min-w-0 flex-1 border-0 bg-transparent focus-visible:ring-0"
            />
            <Button type="submit" variant="ghost" size="icon" aria-label="Search" loading={search?.status === 'loading'}>
              <Search aria-hidden="true" className="size-4" />
            </Button>
          </form>
          {onCreateBuilding && (
            <Button
              variant="outline"
              size="sm"
              className={cn('shrink-0 bg-[var(--surface-bg)] shadow-sm', adding === 'picking' && 'border-[var(--interactive-primary-bg)]')}
              aria-pressed={adding === 'picking'}
              disabled={!view || adding === 'saving'}
              onClick={() => (adding === 'picking' ? setAdding(null) : startAdding())}
            >
              <Building2 aria-hidden="true" className="size-3.5" />
              Add building
            </Button>
          )}
        </div>
        {search && (
          <div role="region" aria-label="Search results" aria-live="polite" className={cn(BAR, 'max-h-72 overflow-y-auto p-1 text-xs shadow-sm')}>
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
      </div>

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

      {/* above the bottom row of controls until there is room beside them */}
      <div className="pointer-events-none absolute inset-x-0 bottom-12 z-10 flex flex-col items-center gap-1.5 px-2.5 text-[11px] text-[var(--text-default)] lg:bottom-2.5 lg:px-14">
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
        {adding === 'picking' ? (
          <div role="status" className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
            <span className="px-2">Click where the new building stands: a building outline, or any spot on the map.</span>
            <Button variant="ghost" size="sm" onClick={() => setAdding(null)}>
              Cancel
            </Button>
          </div>
        ) : adding === 'saving' ? (
          <p role="status" className={cn(BAR, 'px-2.5 py-1')}>
            Adding the building…
          </p>
        ) : placing ? (
          <div role="status" className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
            <span className="px-2">{detailed ? `Click the building on the map that is ${placing.name}.` : `Click the spot on the map where ${placing.name} stands.`}</span>
            <Button variant="ghost" size="sm" onClick={() => setPlacingId(null)}>
              Cancel
            </Button>
          </div>
        ) : selected ? (
          <div className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
            {!pointOf(selected) && <span className="pl-2">{selected.name} is not on the map yet.</span>}
            <Button
              variant="ghost"
              size="sm"
              disabled={!view}
              onClick={() => {
                setAdding(null)
                setPlacingId(selected.id)
              }}
            >
              <MapPin aria-hidden="true" className="size-3.5" />
              {pointOf(selected) ? `Move ${selected.name} on the map` : 'Place on the map'}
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
                <EllipsisVertical aria-hidden="true" className="size-4" />
              </Button>
            )}
          </div>
        ) : unplaced.length > 0 ? (
          <div className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
            <span className="pl-2">Not on the map:</span>
            {unplaced.slice(0, UNPLACED_SHOWN).map((b) => (
              <Button key={b.id} variant="ghost" size="sm" onClick={() => onNodeSelect(`building-${b.id}`)}>
                {b.name}
              </Button>
            ))}
            {unplaced.length > UNPLACED_SHOWN && <span className="px-2 text-[var(--text-muted)]">and {unplaced.length - UNPLACED_SHOWN} more</span>}
          </div>
        ) : !home ? (
          <p className={cn(BAR, 'px-2.5 py-1')}>This site has no saved location yet. Search for an address or place{onCreateBuilding ? ', then use Add building' : ''}.</p>
        ) : null}
      </div>

      <div role="group" aria-label="View controls" className={cn(BAR, 'absolute bottom-2.5 right-2.5 z-10 flex flex-col overflow-hidden')}>
        <Button variant="ghost" size="icon" className="size-7 rounded-none" aria-label="Zoom in" disabled={!view} onClick={() => view?.map.zoomIn()}>
          <Plus className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="size-7 rounded-none border-t border-[var(--border-subtle)]" aria-label="Zoom out" disabled={!view} onClick={() => view?.map.zoomOut()}>
          <Minus className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="size-7 rounded-none border-t border-[var(--border-subtle)]" aria-label="Fit view" disabled={!view} onClick={() => fit(true)}>
          <Maximize className="size-4" />
        </Button>
      </div>
    </div>
  )
}
