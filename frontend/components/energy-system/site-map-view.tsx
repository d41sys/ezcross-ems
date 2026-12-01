'use client'

import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import maplibregl, { type Map as BaseMap } from 'maplibre-gl'
import type { PickingInfo } from '@deck.gl/core'
import { PolygonLayer } from '@deck.gl/layers'
import { MapLibreOverlay } from '@deck.gl/maplibre'
import { EllipsisVertical, MapPin, MapPinOff, Maximize, Minus, Plus } from 'lucide-react'
import { Button, EmptyState } from '@/components/ui'
import { cn } from '@/lib/utils'
import { BASE_MAP_STYLES, fetchBuildingShapes, type Asset, type Building, type LEC } from '@/lib/api'
import { placeBuildings, pointOf, type BuildingShape, type LonLat, type PlacedBuilding } from '@/lib/building-shapes'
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
const ASSET_DOTS = [
  { type: 'SOLAR_PV', name: 'solar', colour: 'var(--accent-solar)' },
  { type: 'BATTERY', name: 'battery', colour: 'var(--node-bess)' },
  { type: 'HEAT_PUMP', name: 'heat pump', colour: 'var(--node-heat-pump)' },
]
const BAR = 'rounded-[var(--radius-md)] border border-[var(--border-default)] bg-[var(--surface-bg)]'

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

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
export function SiteMapView({ buildings, assets, lecs, centre, selectedNodeId, onNodeSelect, onPlaceBuilding, onNodeContextMenu, className }: SiteMapViewProps) {
  const host = useRef<HTMLDivElement>(null)
  const fitted = useRef('')
  const dark = useSyncExternalStore(watchTheme, isDark, () => false)
  const [view, setView] = useState<{ map: BaseMap; overlay: MapLibreOverlay } | null>(null)
  const [, setCameraMoves] = useState(0) // the name pills follow the camera
  const [shapes, setShapes] = useState<BuildingShape[]>([])
  const [shapesFailed, setShapesFailed] = useState(false)
  const [placingId, setPlacingId] = useState<number | null>(null)

  const points = useMemo(() => buildings.map(pointOf).filter((p): p is LonLat => p !== null), [buildings])
  const home = points[0] ?? pointOf(centre)
  // the map is made once, where the site was when it first had a location
  const [start, setStart] = useState(home)
  if (!start && home) setStart(home)

  const areaKey = (points.length > 0 ? points : home ? [home] : []).map((p) => p.map((n) => n.toFixed(4)).join(',')).join(';')
  useEffect(() => {
    if (!areaKey) return
    const request = new AbortController()
    fetchBuildingShapes(areaKey.split(';').map((p) => p.split(',').map(Number) as LonLat), request.signal)
      .then((found) => {
        setShapes(found)
        setShapesFailed(false)
      })
      .catch(() => {
        if (!request.signal.aborted) setShapesFailed(true)
      })
    return () => request.abort()
  }, [areaKey])

  useEffect(() => {
    if (!host.current || !start) return
    const map = new maplibregl.Map({ container: host.current, style: isDark() ? BASE_MAP_STYLES.dark : BASE_MAP_STYLES.light, center: start, zoom: 16.5, ...CAMERA, attributionControl: false })
    map.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: '<a href="https://3dbag.nl" target="_blank" rel="noreferrer">3DBAG</a>' }), 'bottom-right')
    const overlay = new MapLibreOverlay({ interleaved: true, layers: [] })
    map.addControl(overlay)
    // the base map's own building outlines would show through the shapes drawn here
    map.on('styledata', () => {
      for (const layer of map.getStyle().layers) {
        if ('source-layer' in layer && layer['source-layer'] === 'building' && map.getLayoutProperty(layer.id, 'visibility') !== 'none') map.setLayoutProperty(layer.id, 'visibility', 'none')
      }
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

  // Escape leaves placing wherever the focus is: the button that started it is gone by then
  useEffect(() => {
    if (placingId === null) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPlacingId(null)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [placingId])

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
    const palette = readPalette(host.current)
    const picking = placingId !== null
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
        if (picking) {
          if (!hit || !('shape' in hit)) return
          onPlaceBuilding(placingId, hit.shape.centre[1], hit.shape.centre[0])
          setPlacingId(null)
          return
        }
        onNodeSelect(hit && 'placed' in hit ? `building-${hit.placed.building.id}` : '')
      },
      layers: [
        new PolygonLayer<CityPart>({
          id: 'city',
          data: cityParts,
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
  }, [view, cityParts, siteParts, selectedId, placingId, lecs, dark, onNodeSelect, onPlaceBuilding])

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

  if (!start) {
    return (
      <div className={cn('flex size-full items-center justify-center bg-[var(--surface-subtle)]', className)}>
        <EmptyState size="compact" icon={<MapPinOff aria-hidden="true" />} title="This site has no location" description="Add a latitude and longitude to the environment or to one of its buildings to see it here." />
      </div>
    )
  }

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
        {shapesFailed && <p className={cn(BAR, 'px-2.5 py-1')}>Building outlines could not be loaded. Buildings are drawn as boxes.</p>}
        {placing ? (
          <div role="status" className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
            <span className="px-2">Click the building on the map that is {placing.name}.</span>
            <Button variant="ghost" size="sm" onClick={() => setPlacingId(null)}>
              Cancel
            </Button>
          </div>
        ) : selected ? (
          <div className={cn(BAR, 'pointer-events-auto flex items-center gap-1 p-0.5')}>
            {!pointOf(selected) && <span className="pl-2">{selected.name} is not on the map yet.</span>}
            <Button variant="ghost" size="sm" disabled={!view} onClick={() => setPlacingId(selected.id)}>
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
