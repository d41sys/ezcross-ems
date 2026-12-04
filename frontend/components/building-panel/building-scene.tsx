'use client'

import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Canvas, useFrame, useThree, type ThreeEvent } from '@react-three/fiber'
import { Bounds, ContactShadows, Environment, Lightformer, Line, OrbitControls, useGLTF } from '@react-three/drei'
import { Box3, CanvasTexture, Mesh, MeshStandardMaterial, Raycaster, SRGBColorSpace, Vector3, type Group, type Object3D, type MeshBasicMaterial } from 'three'
import { BOILER_MODEL, modelUrl, type BuildingModel } from './building-models'
import { SITE_ASSET_META, type EnergyCarrier, type SiteAsset, type SiteAssetKind } from './site-assets'
import {
  BATTERY_SIZE,
  BatteryCabinet,
  EV_CHARGER_SIZE,
  EvCharger,
  HEAT_PUMP_SIZE,
  HeatPumpUnit,
  Pylon,
  PYLON_ARM,
  SERVICE_HEAD_ENDS,
  ServiceHead,
  RoofPvArray,
  planRoofPv,
  type RoofPvPlan,
} from './site-props'

/** Screen point (CSS px from the canvas' top-left) above the active asset. */
export interface AssetAnchor {
  x: number
  y: number
}

export interface BuildingSceneProps {
  building: BuildingModel
  assets: readonly SiteAsset[]
  /** Asset highlighted by hover (scene or list) or pinned by click. */
  activeId: string | null
  /** Pointer entered (`over`) or left an asset's hit box. */
  onHover: (id: string, over: boolean) => void
  onSelect: (id: string) => void
  /** Click on empty space (not on an asset): clears the pinned asset. */
  onDeselect: () => void
  /** Where the active asset's top sits on screen; the preview places the hover card there. */
  onAnchor: (anchor: AssetAnchor | null) => void
  interactive: boolean
  autoRotate: boolean
  onReady: () => void
}

type Vec3 = [number, number, number]

/** Hover glow follows the energy-system canvas tokens (electricity green, heat red). */
const CARRIER_TOKEN: Record<EnergyCarrier, string> = {
  electricity: '--success-solid',
  heat: '--danger-solid',
}

interface SceneTheme extends Record<EnergyCarrier, string> {
  dark: boolean
}

function readSceneTheme(): SceneTheme {
  const root = document.documentElement
  const style = getComputedStyle(root)
  return {
    electricity: style.getPropertyValue(CARRIER_TOKEN.electricity).trim() || 'green',
    heat: style.getPropertyValue(CARRIER_TOKEN.heat).trim() || 'red',
    dark: root.classList.contains('dark'),
  }
}

/** Carrier token colours and light/dark, re-read when the theme class on <html> changes. */
function useSceneTheme() {
  const [theme, setTheme] = useState(readSceneTheme)
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(readSceneTheme()))
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme', 'style'] })
    return () => observer.disconnect()
  }, [])
  return theme
}

/** Service-drop wire colour per theme (3D material, sRGB — not a UI token). */
const WIRE = { light: 0x3b4149, dark: 0xa3abb5 } as const

/** Site floor per theme (3D material, sRGB): a quiet paved tone that reads on the pane's surface. */
const FLOOR = { light: 0xe9ebe8, dark: 0x2a2e2b } as const

/** Radial alpha ramp (opaque centre → transparent rim): the floor and the hover disc fade out instead of ending in an edge. */
function radialFade(inner: number): CanvasTexture {
  const size = 256
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = size
  const ctx = canvas.getContext('2d')!
  const gradient = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2)
  gradient.addColorStop(0, '#fff')
  gradient.addColorStop(inner, '#fff')
  gradient.addColorStop(1, '#000')
  ctx.fillStyle = gradient
  ctx.fillRect(0, 0, size, size)
  const texture = new CanvasTexture(canvas)
  texture.colorSpace = SRGBColorSpace
  return texture
}

/** Soft round floor under the site: receives the shadows, fades into the pane at its rim. */
function SiteFloor({ radius, dark }: { radius: number; dark: boolean }) {
  const alpha = useMemo(() => radialFade(0.62), [])
  useEffect(() => () => alpha.dispose(), [alpha])
  return (
    <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.001, 0]} receiveShadow>
      <circleGeometry args={[radius, 96]} />
      <meshStandardMaterial color={dark ? FLOOR.dark : FLOOR.light} alphaMap={alpha} transparent depthWrite={false} roughness={1} />
    </mesh>
  )
}

/** Carrier-coloured glow disc under the active ground asset; eases in and out instead of popping. */
function HoverBase({ active, color, radius }: { active: boolean; color: string; radius: number }) {
  const alpha = useMemo(() => radialFade(0.15), [])
  const material = useRef<MeshBasicMaterial>(null)
  const { invalidate } = useThree()
  useEffect(() => () => alpha.dispose(), [alpha])
  useEffect(() => invalidate(), [active, invalidate])
  useFrame((_, delta) => {
    const m = material.current
    if (!m) return
    const target = active ? 0.55 : 0
    if (Math.abs(m.opacity - target) < 0.01) {
      m.opacity = target
      return
    }
    m.opacity += (target - m.opacity) * Math.min(1, delta * 12)
    invalidate()
  })
  return (
    <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.003, 0]} renderOrder={1}>
      <circleGeometry args={[radius, 64]} />
      <meshBasicMaterial ref={material} color={color} alphaMap={alpha} transparent opacity={0} depthWrite={false} />
    </mesh>
  )
}

/** Emissive strength of the hover/pin tint: enough to read the carrier colour, not enough to flatten the shading. */
const GLOW_INTENSITY = 0.28

/**
 * Clones a GLB (an Object3D has one parent; materials are cloned so one
 * instance can glow alone), applies yaw + scale, then grounds and centres it.
 */
function useModel(model: BuildingModel, scale = 1) {
  const { scene } = useGLTF(modelUrl(model))
  return useMemo(() => {
    const object = scene.clone(true)
    object.traverse((child) => {
      if (!(child instanceof Mesh)) return
      child.castShadow = true
      child.receiveShadow = true
      child.material = Array.isArray(child.material) ? child.material.map((m) => m.clone()) : child.material.clone()
    })
    object.rotation.y = model.rotationY ?? 0
    object.scale.setScalar(scale)
    const box = new Box3().setFromObject(object)
    const center = box.getCenter(new Vector3())
    object.position.set(-center.x, -box.min.y, -center.z)
    return { object, size: box.getSize(new Vector3()) }
  }, [scene, model, scale])
}

/** Tints every standard material; LEDs keep their own emission when the glow is off. */
function setGlow(object: Object3D, color: string | null) {
  object.traverse((child) => {
    if (!(child instanceof Mesh)) return
    for (const material of Array.isArray(child.material) ? child.material : [child.material]) {
      if (!(material instanceof MeshStandardMaterial)) continue
      const base = material.userData.baseEmissive as { color: number; intensity: number } | undefined
      material.emissive.set(color ?? base?.color ?? 0x000000)
      material.emissiveIntensity = color ? GLOW_INTENSITY : (base?.intensity ?? 0)
    }
  })
}

/** Boiler tank (Kenney GLB) set back so it stands against the wall like the procedural props. */
function BoilerTank() {
  const { object, size } = useModel(BOILER_MODEL, BOILER_MODEL.scale)
  return (
    <group position={[0, 0, size.z / 2 + 0.02]}>
      <primitive object={object} />
    </group>
  )
}

interface AssetObjectProps {
  /** Ground assets get a glow disc under them when active; roof PV does not. */
  grounded?: boolean
  asset: SiteAsset
  position: Vec3
  rotationY: number
  scale: number
  active: boolean
  color: string
  onHover: (id: string, over: boolean) => void
  onSelect: (id: string) => void
  onAnchor: (id: string, point: Vector3) => void
  children: ReactNode
}

/**
 * One asset: its visual content plus a single invisible hit box around it.
 * Hovering one box (instead of every sub-mesh) keeps the hover stable.
 */
function AssetObject({ asset, position, rotationY, scale, active, color, onHover, onSelect, onAnchor, grounded = true, children }: AssetObjectProps) {
  const content = useRef<Group>(null)
  const [hitBox, setHitBox] = useState<{ center: Vec3; size: Vec3 } | null>(null)
  const { gl, invalidate } = useThree()

  useLayoutEffect(() => {
    const group = content.current
    if (!group) return
    group.updateWorldMatrix(true, true)
    const box = new Box3().setFromObject(group)
    const center = box.getCenter(new Vector3())
    const size = box.getSize(new Vector3())
    const pad = 0.04
    setHitBox({ center: center.toArray() as Vec3, size: [size.x + pad, size.y + pad, size.z + pad] })
    onAnchor(asset.id, new Vector3(center.x, box.max.y, center.z))
  }, [asset.id, position, rotationY, scale, onAnchor])

  useEffect(() => {
    if (content.current) setGlow(content.current, active ? color : null)
    invalidate()
  }, [active, color, invalidate])

  return (
    <>
      <group ref={content} position={position} rotation={[0, rotationY, 0]} scale={scale}>
        {children}
      </group>
      {grounded && hitBox ? (
        <group position={[hitBox.center[0], 0, hitBox.center[2]]}>
          <HoverBase active={active} color={color} radius={Math.max(hitBox.size[0], hitBox.size[2]) * 0.85} />
        </group>
      ) : null}
      {hitBox ? (
        <mesh
          position={hitBox.center}
          scale={hitBox.size}
          onPointerOver={(event: ThreeEvent<PointerEvent>) => {
            event.stopPropagation()
            setCanvasCursor(gl.domElement, 'pointer')
            onHover(asset.id, true)
          }}
          onPointerOut={() => {
            setCanvasCursor(gl.domElement, '')
            onHover(asset.id, false)
          }}
          onClick={(event) => {
            event.stopPropagation()
            onSelect(asset.id)
          }}
        >
          <boxGeometry />
          <meshBasicMaterial visible={false} />
        </mesh>
      ) : null}
    </>
  )
}

function setCanvasCursor(domElement: HTMLElement, cursor: string) {
  domElement.style.cursor = cursor
}

/** Reports the active asset's screen anchor whenever it moves (hover, orbit, resize). */
function AnchorTracker({ activeId, anchorsRef, onAnchor }: { activeId: string | null; anchorsRef: React.RefObject<Map<string, Vector3>>; onAnchor: (anchor: AssetAnchor | null) => void }) {
  const last = useRef('')
  useFrame(({ camera, size }) => {
    const point = activeId ? anchorsRef.current.get(activeId) : undefined
    let next: AssetAnchor | null = null
    if (point) {
      const ndc = point.clone().project(camera)
      next = { x: ((ndc.x + 1) / 2) * size.width, y: ((1 - ndc.y) / 2) * size.height }
    }
    const key = next ? `${activeId}:${Math.round(next.x)}:${Math.round(next.y)}` : ''
    if (key === last.current) return
    last.current = key
    onAnchor(next)
  })
  return null
}

interface Spot {
  position: Vec3
  rotationY: number
}

interface ServiceDrop {
  /** Wall bracket (wall frame: faces +z) where the wires enter the building. */
  head: Spot
  /** Each wire from a pylon insulator to the bracket, as a sagging polyline. */
  wires: Vec3[][]
}

interface SiteLayout {
  spots: Partial<Record<SiteAssetKind, Spot>>
  pv: RoofPvPlan | null
  /** Props are drawn larger next to large buildings. */
  scale: number
  pylonHeight: number
  serviceDrop: ServiceDrop | null
}

/** A hanging wire: straight between the ends, sagging by `sag` at mid-span (parabolic ≈ catenary for shallow sag). */
function hangingWire(a: Vector3, b: Vector3, sag: number, segments = 24): Vec3[] {
  return Array.from({ length: segments + 1 }, (_, i) => {
    const t = i / segments
    const p = a.clone().lerp(b, t)
    p.y -= sag * 4 * t * (1 - t)
    return p.toArray() as Vec3
  })
}

/** Along the right wall (seen by the camera), front to back. */
const RIGHT_WALL: readonly SiteAssetKind[] = ['heatPump', 'battery', 'boiler']
const WALL_WIDTH: Partial<Record<SiteAssetKind, number>> = {
  heatPump: HEAT_PUMP_SIZE.width,
  battery: BATTERY_SIZE.width,
  boiler: 0.4,
  evCharger: EV_CHARGER_SIZE.width,
}

/**
 * Places each asset against the building: PV on the roof, heat pump, battery
 * and boiler against the right wall, the EV charger (post + car) against the
 * front wall and the grid pylon at the front-left corner. Wall positions come
 * from rays cast at the real facade, so props sit flush with it.
 */
function planSite(object: Object3D, size: Vector3, kinds: ReadonlySet<SiteAssetKind>): SiteLayout {
  object.updateMatrixWorld(true)
  const hw = size.x / 2
  const hd = size.z / 2
  const scale = Math.min(1.6, Math.max(1, Math.sqrt(size.x * size.z) / 1.15))
  const raycaster = new Raycaster()
  const wallAt = (origin: Vector3, direction: Vector3, fallback: number, axis: 'x' | 'z') => {
    raycaster.set(origin, direction)
    const hit = raycaster.intersectObject(object, true)[0]
    return hit ? hit.point[axis] : fallback
  }
  const low = Math.min(0.12, size.y * 0.2)
  const gap = 0.07 * scale
  const pylonHeight = Math.min(2, Math.max(1.25, size.y * 0.85))
  const spots: SiteLayout['spots'] = {}

  let z = hd - 0.1 * scale
  for (const kind of RIGHT_WALL) {
    if (!kinds.has(kind)) continue
    const width = (WALL_WIDTH[kind] ?? 0.3) * scale
    const at = z - width / 2
    const x = wallAt(new Vector3(hw + 2, low, at), new Vector3(-1, 0, 0), hw, 'x')
    spots[kind] = { position: [x + 0.004, 0, at], rotationY: Math.PI / 2 }
    z -= width + gap
  }

  if (kinds.has('evCharger')) {
    const width = EV_CHARGER_SIZE.width * scale
    const at = hw - 0.08 * scale - width / 2
    const front = wallAt(new Vector3(at, low, hd + 2), new Vector3(0, 0, -1), hd, 'z')
    spots.evCharger = { position: [at, 0, front + 0.004], rotationY: 0 }
  }

  let serviceDrop: ServiceDrop | null = null
  if (kinds.has('grid')) {
    const grid: Spot = { position: [-hw - 0.25 * scale, 0, hd + 0.35 * scale], rotationY: Math.PI / 2 }
    spots.grid = grid

    // Service drop: the lower-arm insulators to a bracket on the left wall, just behind the front corner.
    const attachY = Math.min(0.6, size.y * 0.55)
    const headZ = hd - 0.18 * scale
    const wallX = wallAt(new Vector3(-hw - 2, attachY, headZ), new Vector3(1, 0, 0), -hw, 'x')
    // Wall frame faces -x: rotating by -90° maps local (x, y, z) to world (-z, y, x).
    const head: Spot = { position: [wallX - 0.004, attachY, headZ], rotationY: -Math.PI / 2 }
    const [gx, , gz] = grid.position
    const insulatorY = (PYLON_ARM.y - PYLON_ARM.insulator) * pylonHeight
    const wires = SERVICE_HEAD_ENDS.map(([lx, ly, lz]) => {
      // The pylon is turned 90° too, so its arm runs along z; pair each end with the insulator on its side.
      const side = Math.sign(lx)
      const from = new Vector3(gx, insulatorY, gz + side * PYLON_ARM.span * pylonHeight)
      const to = new Vector3(head.position[0] - lz * scale, attachY + ly * scale, headZ + lx * scale)
      const span = Math.hypot(from.x - to.x, from.z - to.z)
      return hangingWire(from, to, 0.08 * span)
    })
    serviceDrop = { head, wires }
  }

  return {
    spots,
    pv: kinds.has('pv') ? planRoofPv(object, size) : null,
    scale,
    pylonHeight,
    serviceDrop,
  }
}

function Site({ building, assets, activeId, onHover, onSelect, onAnchor, onReady, onFloor }: Omit<BuildingSceneProps, 'interactive' | 'autoRotate' | 'onDeselect'> & { onFloor: (radius: number) => void }) {
  const { object, size } = useModel(building)
  const theme = useSceneTheme()
  const wire = WIRE[theme.dark ? 'dark' : 'light']
  const anchorsRef = useRef(new Map<string, Vector3>())
  const registerAnchor = useCallback((id: string, point: Vector3) => {
    anchorsRef.current.set(id, point)
  }, [])
  const layout = useMemo(() => planSite(object, size, new Set(assets.map((a) => a.kind))), [object, size, assets])
  const gridActive = activeId === 'grid'

  // The Suspense boundary commits only once every GLB below resolved: the site is on screen.
  useEffect(onReady, [onReady])

  // Floor radius: the building's half-diagonal plus room for the props around it.
  useEffect(() => {
    onFloor(Math.hypot(size.x, size.z) / 2 + 0.75 * layout.scale)
  }, [size, layout.scale, onFloor])

  return (
    <group>
      <primitive object={object} />
      {layout.serviceDrop ? (
        <group>
          <group position={layout.serviceDrop.head.position} rotation={[0, layout.serviceDrop.head.rotationY, 0]} scale={layout.scale}>
            <ServiceHead />
          </group>
          {layout.serviceDrop.wires.map((points, i) => (
            <Line key={i} points={points} color={gridActive ? theme.electricity : wire} lineWidth={gridActive ? 2 : 1.4} />
          ))}
        </group>
      ) : null}
      {assets.map((asset) => {
        const common = {
          asset,
          active: asset.id === activeId,
          color: theme[SITE_ASSET_META[asset.kind].carrier],
          onHover,
          onSelect,
          onAnchor: registerAnchor,
        }
        if (asset.kind === 'pv') {
          if (!layout.pv || layout.pv.panels.length === 0) return null
          return (
            <AssetObject key={asset.id} {...common} grounded={false} position={[0, 0, 0]} rotationY={0} scale={1}>
              <RoofPvArray plan={layout.pv} />
            </AssetObject>
          )
        }
        const spot = layout.spots[asset.kind]
        if (!spot) return null
        return (
          <AssetObject key={asset.id} {...common} position={spot.position} rotationY={spot.rotationY} scale={layout.scale}>
            {asset.kind === 'heatPump' ? <HeatPumpUnit /> : null}
            {asset.kind === 'battery' ? <BatteryCabinet /> : null}
            {asset.kind === 'evCharger' ? <EvCharger /> : null}
            {asset.kind === 'boiler' ? <BoilerTank /> : null}
            {asset.kind === 'grid' ? <Pylon height={layout.pylonHeight / layout.scale} /> : null}
          </AssetObject>
        )
      })}
      <AnchorTracker activeId={activeId} anchorsRef={anchorsRef} onAnchor={onAnchor} />
    </group>
  )
}

/**
 * WebGL scene for BuildingPreview. Loaded with `React.lazy` so three.js stays
 * out of the main bundle; never import it directly.
 */
export default function BuildingScene({ interactive, autoRotate, onDeselect, ...site }: BuildingSceneProps) {
  const fitKey = `${site.building.kit}/${site.building.file}:${site.assets.map((a) => a.kind).join()}`
  const [floorRadius, setFloorRadius] = useState(0)
  const theme = useSceneTheme()

  return (
    <Canvas
      orthographic
      // Explicit PCF: bare `shadows` makes R3F pick PCFSoftShadowMap, which three removed (it warns and falls back to PCF).
      shadows="percentage"
      dpr={[1, 2]}
      frameloop={autoRotate ? 'always' : 'demand'}
      camera={{ position: [7, 5.5, 7], zoom: 100, near: -50, far: 100 }}
      gl={{ antialias: true, alpha: true, preserveDrawingBuffer: true }}
      onPointerMissed={onDeselect}
      aria-hidden
    >
      <hemisphereLight intensity={1.1} />
      <directionalLight
        position={[4, 8, 5]}
        intensity={2}
        castShadow
        shadow-mapSize={[2048, 2048]}
        shadow-bias={-0.0004}
        shadow-normalBias={0.02}
        shadow-radius={3}
      />
      <directionalLight position={[-5, 3, -2]} intensity={0.45} />
      {/* Soft studio reflections for glass, PV and metal: procedural light panels, no HDR download. */}
      <Environment resolution={64} frames={1}>
        <Lightformer form="rect" intensity={1.4} position={[0, 6, 0]} rotation={[Math.PI / 2, 0, 0]} scale={[12, 12, 1]} />
        <Lightformer form="rect" intensity={0.8} position={[6, 2.5, 6]} rotation={[0, Math.PI / 4, 0]} scale={[8, 3, 1]} />
        <Lightformer form="rect" intensity={0.35} position={[-6, 2, -3]} rotation={[0, -Math.PI / 3, 0]} scale={[6, 3, 1]} />
      </Environment>
      <Suspense fallback={null}>
        <Bounds key={fitKey} fit clip observe margin={1.08}>
          <Site {...site} onFloor={setFloorRadius} />
        </Bounds>
        {/* Outside Bounds so the floor never shrinks the framing of the building. */}
        {floorRadius > 0 ? <SiteFloor radius={floorRadius} dark={theme.dark} /> : null}
        <ContactShadows position={[0, 0.002, 0]} opacity={theme.dark ? 0.5 : 0.35} scale={12} blur={2.8} far={3} resolution={1024} />
      </Suspense>
      <OrbitControls
        makeDefault
        enabled={interactive}
        enablePan={false}
        enableZoom={false}
        autoRotate={autoRotate}
        autoRotateSpeed={0.8}
        minPolarAngle={Math.PI / 5}
        maxPolarAngle={Math.PI / 2.4}
      />
    </Canvas>
  )
}
