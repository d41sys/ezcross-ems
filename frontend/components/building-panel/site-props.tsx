'use client'

import { useEffect, useMemo } from 'react'
import {
  BoxGeometry,
  CanvasTexture,
  CatmullRomCurve3,
  Color,
  CylinderGeometry,
  Matrix4,
  MeshStandardMaterial,
  Quaternion,
  Raycaster,
  SRGBColorSpace,
  Vector3,
  type BufferGeometry,
  type Object3D,
} from 'three'

/**
 * Procedural energy-asset props for the building preview (no external models,
 * so no licence to track). Kit units: a storey of the Kenney buildings is about
 * 0.35, so props are drawn ~2.5× real size to stay readable next to them.
 *
 * Wall-mounted props share one local frame: the wall is the z = 0 plane, the
 * prop stands on y = 0 and faces +z; the placer rotates +z away from the wall.
 */

/** Material colours (sRGB). 3D surfaces, not UI: DS tokens do not apply. */
const PALETTE = {
  casing: 0xe8eaed,
  casingShade: 0xc7ccd3,
  dark: 0x363b42,
  grille: 0x24282e,
  steel: 0x8a929b,
  copper: 0xb5793f,
  led: 0x2fbf71,
  carBody: 0x3d6fd6,
  glass: 0x1f2935,
  tyre: 0x1b1d20,
  pvCell: 0x1c3354,
  pvLine: 0x7896bf,
  pvFrame: 0xd5dae0,
  insulator: 0x56606c,
} as const

type Tone = keyof typeof PALETTE

const UP = new Vector3(0, 1, 0)

/**
 * One material set per prop instance so a single asset can glow alone.
 * `userData.baseEmissive` keeps LED emission across glow on/off.
 */
function useMaterials<const T extends Tone>(tones: readonly T[]): Record<T, MeshStandardMaterial> {
  const materials = useMemo(() => {
    const entries = tones.map((tone) => {
      const material = new MeshStandardMaterial({ color: PALETTE[tone], roughness: 0.6, metalness: tone === 'steel' || tone === 'copper' ? 0.5 : 0.05 })
      if (tone === 'led') {
        material.emissive = new Color(PALETTE.led)
        material.emissiveIntensity = 0.8
        material.userData.baseEmissive = { color: PALETTE.led, intensity: 0.8 }
      }
      if (tone === 'glass') material.roughness = 0.25
      if (tone === 'pvCell') {
        material.color.set(0xffffff)
        material.map = pvCellTexture()
        material.roughness = 0.3
        material.metalness = 0.2
      }
      return [tone, material] as const
    })
    return Object.fromEntries(entries) as Record<T, MeshStandardMaterial>
    // The tone list is a static literal per prop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => () => Object.values<MeshStandardMaterial>(materials).forEach((m) => m.dispose()), [materials])
  return materials
}

// ── Heat pump: outdoor unit with a round fan grille ─────────────────────────

export const HEAT_PUMP_SIZE = { width: 0.32, height: 0.25, depth: 0.13 }

export function HeatPumpUnit() {
  const m = useMaterials(['casing', 'casingShade', 'grille', 'steel', 'dark', 'copper'])
  const { width: w, height: h, depth: d } = HEAT_PUMP_SIZE
  const lift = 0.025
  const cy = lift + h / 2
  const fanX = -w / 2 + h / 2
  const face = 0.02 + d
  return (
    <group>
      <mesh material={m.casing} position={[0, cy, 0.02 + d / 2]} castShadow receiveShadow>
        <boxGeometry args={[w, h, d]} />
      </mesh>
      {/* Fan: dark disc, concentric guard rings, cross spokes and hub. */}
      <mesh material={m.grille} position={[fanX, cy, face + 0.001]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[h * 0.4, h * 0.4, 0.004, 32]} />
      </mesh>
      {[0.4, 0.29, 0.18].map((r) => (
        <mesh key={r} material={m.steel} position={[fanX, cy, face + 0.004]}>
          <torusGeometry args={[h * r, 0.0035, 6, 36]} />
        </mesh>
      ))}
      {[Math.PI / 4, -Math.PI / 4].map((angle) => (
        <mesh key={angle} material={m.steel} position={[fanX, cy, face + 0.004]} rotation={[0, 0, angle]}>
          <boxGeometry args={[h * 0.8, 0.005, 0.003]} />
        </mesh>
      ))}
      <mesh material={m.steel} position={[fanX, cy, face + 0.006]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.018, 0.018, 0.006, 16]} />
      </mesh>
      {/* Service panel louvres on the right. */}
      {[-0.06, -0.02, 0.02, 0.06].map((y) => (
        <mesh key={y} material={m.casingShade} position={[w / 2 - 0.045, cy + y, face + 0.002]}>
          <boxGeometry args={[0.055, 0.008, 0.004]} />
        </mesh>
      ))}
      {/* Feet and refrigerant pipes into the wall. */}
      {[-w / 2 + 0.03, w / 2 - 0.03].map((x) => (
        <mesh key={x} material={m.dark} position={[x, lift / 2, 0.02 + d / 2]} castShadow>
          <boxGeometry args={[0.03, lift, d + 0.01]} />
        </mesh>
      ))}
      {[0.07, 0.1].map((y) => (
        <mesh key={y} material={m.copper} position={[w / 2 - 0.03, y, 0.01]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.007, 0.007, 0.03, 8]} />
        </mesh>
      ))}
    </group>
  )
}

// ── Battery: wall cabinet with a charge-level strip ─────────────────────────

export const BATTERY_SIZE = { width: 0.2, height: 0.34, depth: 0.11 }

export function BatteryCabinet() {
  const m = useMaterials(['casing', 'dark', 'led', 'casingShade'])
  const { width: w, height: h, depth: d } = BATTERY_SIZE
  const plinth = 0.02
  const face = 0.01 + d
  return (
    <group>
      <mesh material={m.dark} position={[0, plinth / 2, 0.01 + d / 2]} castShadow>
        <boxGeometry args={[w - 0.01, plinth, d - 0.01]} />
      </mesh>
      <mesh material={m.casing} position={[0, plinth + h / 2, 0.01 + d / 2]} castShadow receiveShadow>
        <boxGeometry args={[w, h, d]} />
      </mesh>
      {/* Door seam, handle and four charge bars. */}
      <mesh material={m.casingShade} position={[0, plinth + h / 2, face + 0.001]}>
        <boxGeometry args={[0.004, h * 0.86, 0.003]} />
      </mesh>
      <mesh material={m.dark} position={[0.025, plinth + h * 0.5, face + 0.004]}>
        <boxGeometry args={[0.008, 0.05, 0.008]} />
      </mesh>
      {[0, 1, 2, 3].map((i) => (
        <mesh key={i} material={m.led} position={[-w / 4, plinth + h * 0.62 + i * 0.022, face + 0.002]}>
          <boxGeometry args={[0.045, 0.012, 0.004]} />
        </mesh>
      ))}
    </group>
  )
}

// ── EV charger: charging post with a cable to a parked car ──────────────────

export const EV_CHARGER_SIZE = { width: 0.56, height: 0.4, depth: 0.62 }

const EV_POST_X = -0.2
const EV_CAR = { x: 0.08, z: 0.36 }
/** Charging cable: from the post's holster, along the ground, up to the car's port. */
const EV_CABLE = new CatmullRomCurve3([
  new Vector3(EV_POST_X + 0.05, 0.3, 0.06),
  new Vector3(EV_POST_X + 0.09, 0.12, 0.12),
  new Vector3(EV_POST_X + 0.1, 0.012, 0.2),
  new Vector3(EV_CAR.x - 0.14, 0.012, EV_CAR.z - 0.12),
  new Vector3(EV_CAR.x - 0.12, 0.09, EV_CAR.z - 0.14),
])

export function EvCharger() {
  const m = useMaterials(['casing', 'dark', 'led', 'grille', 'carBody', 'glass', 'tyre'])
  const postX = EV_POST_X
  return (
    <group>
      {/* Post */}
      <mesh material={m.dark} position={[postX, 0.005, 0.06]}>
        <boxGeometry args={[0.1, 0.01, 0.08]} />
      </mesh>
      <mesh material={m.dark} position={[postX, 0.14, 0.06]} castShadow>
        <boxGeometry args={[0.05, 0.28, 0.045]} />
      </mesh>
      <mesh material={m.casing} position={[postX, 0.33, 0.06]} castShadow>
        <boxGeometry args={[0.1, 0.14, 0.06]} />
      </mesh>
      <mesh material={m.grille} position={[postX, 0.35, 0.092]}>
        <boxGeometry args={[0.064, 0.04, 0.004]} />
      </mesh>
      <mesh material={m.led} position={[postX, 0.3, 0.092]}>
        <boxGeometry args={[0.064, 0.01, 0.004]} />
      </mesh>
      <mesh material={m.dark} position={[postX + 0.05, 0.3, 0.06]} rotation={[0, 0, Math.PI / 2]}>
        <cylinderGeometry args={[0.014, 0.014, 0.02, 12]} />
      </mesh>
      <mesh material={m.grille}>
        <tubeGeometry args={[EV_CABLE, 40, 0.007, 6, false]} />
      </mesh>
      {/* Car, nose towards the wall */}
      <group position={[EV_CAR.x, 0, EV_CAR.z]}>
        <mesh material={m.carBody} position={[0, 0.07, 0]} castShadow>
          <boxGeometry args={[0.22, 0.08, 0.46]} />
        </mesh>
        <mesh material={m.glass} position={[0, 0.14, 0.03]} castShadow>
          <boxGeometry args={[0.2, 0.07, 0.24]} />
        </mesh>
        <mesh material={m.carBody} position={[0, 0.178, 0.03]}>
          <boxGeometry args={[0.2, 0.012, 0.2]} />
        </mesh>
        {[
          [-0.11, -0.15],
          [0.11, -0.15],
          [-0.11, 0.15],
          [0.11, 0.15],
        ].map(([x, z]) => (
          <mesh key={`${x}${z}`} material={m.tyre} position={[x, 0.04, z]} rotation={[0, 0, Math.PI / 2]} castShadow>
            <cylinderGeometry args={[0.04, 0.04, 0.03, 16]} />
          </mesh>
        ))}
      </group>
    </group>
  )
}

// ── Grid: lattice transmission pylon ────────────────────────────────────────

/**
 * Lower cross arm of the pylon, in units of the pylon height: the arm level,
 * its half span along local x and the insulator length. The service drop to
 * the building hangs from the bottom of these insulators.
 */
export const PYLON_ARM = { y: 0.7, span: 0.34, insulator: 0.07 } as const

/** Unit 4-sided strut along +y; each instance scales it to (radius, length, radius). */
const UNIT_STRUT = new CylinderGeometry(1, 1, 1, 4, 1)

/** Instance transform of a strut from `a` to `b`. */
function strut(a: Vector3, b: Vector3, radius: number): Matrix4 {
  const direction = b.clone().sub(a)
  const length = direction.length()
  const rotation = new Quaternion().setFromUnitVectors(UP, direction.normalize())
  return new Matrix4().compose(a.clone().add(b).multiplyScalar(0.5), rotation, new Vector3(radius, length, radius))
}

/** Steel lattice + insulator struts for a pylon `height` units tall. */
function buildPylon(height: number): { steel: Matrix4[]; insulators: Matrix4[] } {
  const s = height
  const v = (x: number, y: number, z: number) => new Vector3(x * s, y * s, z * s)
  const leg = 0.008
  const brace = 0.004
  const steel: Matrix4[] = []
  // Tapered body: half-width per level, from the footing to the arm level.
  const levels = [0, 0.16, 0.31, 0.45, 0.58, 0.7]
  const halfAt = (y: number) => 0.11 - (0.11 - 0.035) * (y / 0.7)
  const corners = (y: number) => {
    const h = halfAt(y)
    return [v(-h, y, -h), v(h, y, -h), v(h, y, h), v(-h, y, h)]
  }
  for (let i = 0; i < levels.length - 1; i++) {
    const lo = corners(levels[i])
    const hi = corners(levels[i + 1])
    for (let c = 0; c < 4; c++) {
      const n = (c + 1) % 4
      steel.push(strut(lo[c], hi[c], leg * s))
      steel.push(strut(hi[c], hi[n], brace * s))
      steel.push(strut(lo[c], hi[n], brace * s))
      steel.push(strut(lo[n], hi[c], brace * s))
    }
  }
  // Peak above the arms.
  const top = corners(0.7)
  const peak = v(0, 1, 0)
  const waist = corners(0.86).map((p) => p.multiplyScalar(0.7))
  for (let c = 0; c < 4; c++) {
    steel.push(strut(top[c], waist[c], leg * s))
    steel.push(strut(waist[c], peak, leg * s))
    steel.push(strut(waist[c], waist[(c + 1) % 4], brace * s))
  }
  // Two cross arms (lower wide, upper narrow) along x, an insulator hanging from each tip.
  const insulators: Matrix4[] = []
  for (const [y, span] of [
    [PYLON_ARM.y, PYLON_ARM.span],
    [0.86, 0.24],
  ] as const) {
    const h = y === PYLON_ARM.y ? halfAt(PYLON_ARM.y) : halfAt(PYLON_ARM.y) * 0.7
    for (const side of [-1, 1]) {
      const tip = v(side * span, y, 0)
      steel.push(strut(v(side * h, y, -h), tip, brace * 1.4 * s))
      steel.push(strut(v(side * h, y, h), tip, brace * 1.4 * s))
      steel.push(strut(v(side * h, y + 0.05, 0), tip, brace * s))
      insulators.push(strut(tip, v(side * span, y - PYLON_ARM.insulator, 0), 0.012 * s))
    }
  }
  return { steel, insulators }
}

/** One draw call for many copies of `geometry`, one per matrix. */
function Instances({ geometry, material, matrices, receiveShadow = false }: { geometry: BufferGeometry; material: MeshStandardMaterial; matrices: readonly Matrix4[]; receiveShadow?: boolean }) {
  return (
    <instancedMesh
      args={[geometry, material, matrices.length]}
      ref={(mesh) => {
        if (!mesh) return
        matrices.forEach((matrix, i) => mesh.setMatrixAt(i, matrix))
        mesh.instanceMatrix.needsUpdate = true
        mesh.computeBoundingBox()
        mesh.computeBoundingSphere()
      }}
      castShadow
      receiveShadow={receiveShadow}
    />
  )
}

export function Pylon({ height }: { height: number }) {
  const m = useMaterials(['steel', 'insulator'])
  const parts = useMemo(() => buildPylon(height), [height])
  return (
    <group>
      <Instances geometry={UNIT_STRUT} material={m.steel} matrices={parts.steel} />
      <Instances geometry={UNIT_STRUT} material={m.insulator} matrices={parts.insulators} />
    </group>
  )
}

// ── Service head: wall bracket where the service drop enters the building ────

type Vec3 = [number, number, number]

/** Where the two wires end, in the wall frame (x along the wall, z out of it). */
export const SERVICE_HEAD_ENDS: readonly Vec3[] = [
  [-0.04, 0, 0.07],
  [0.04, 0, 0.07],
]

/** Steel standoff bracket on the wall with two insulators, one per incoming wire. */
export function ServiceHead() {
  const m = useMaterials(['steel', 'insulator', 'dark'])
  return (
    <group>
      <mesh material={m.dark} position={[0, 0, 0.004]} castShadow>
        <boxGeometry args={[0.12, 0.035, 0.008]} />
      </mesh>
      <mesh material={m.steel} position={[0, 0, 0.035]} castShadow>
        <boxGeometry args={[0.1, 0.008, 0.06]} />
      </mesh>
      {SERVICE_HEAD_ENDS.map(([x, , z]) => (
        <mesh key={x} material={m.insulator} position={[x, 0.012, z]} castShadow>
          <cylinderGeometry args={[0.009, 0.012, 0.03, 10]} />
        </mesh>
      ))}
    </group>
  )
}

// ── PV: panels laid on the building's roof ──────────────────────────────────

export interface RoofPvPlan {
  /** Instance transforms of a unit box (scale carries the panel size). */
  panels: Matrix4[]
  frames: Matrix4[]
}


interface RoofHit {
  point: Vector3
  normal: Vector3
}

/**
 * Casts a grid of rays down onto the building, keeps the largest roof plane
 * (flat or pitched, favouring planes that face the camera at +x/+z) and lays
 * one panel per grid cell whose corners all land on that plane. Flat roofs get
 * rows tilted towards +z; pitched roofs get panels flush with the roof.
 */
export function planRoofPv(building: Object3D, size: Vector3): RoofPvPlan {
  building.updateMatrixWorld(true)
  const raycaster = new Raycaster()
  const down = new Vector3(0, -1, 0)
  const top = size.y + 1
  const cast = (x: number, z: number): RoofHit | null => {
    raycaster.set(new Vector3(x, top, z), down)
    const hit = raycaster.intersectObject(building, true)[0]
    if (!hit?.face) return null
    const normal = hit.face.normal.clone().transformDirection(hit.object.matrixWorld)
    if (normal.y < 0) normal.negate()
    return { point: hit.point.clone(), normal }
  }

  const hw = size.x / 2
  const hd = size.z / 2
  const pitch = Math.min(0.2, Math.max(0.1, Math.min(size.x, size.z) / 7))
  const cols = Math.floor((size.x * 0.94) / pitch)
  const rows = Math.floor((size.z * 0.94) / pitch)
  const x0 = -((cols - 1) * pitch) / 2
  const z0 = -((rows - 1) * pitch) / 2

  // Group hits by plane (quantised normal + offset).
  const planes = new Map<string, { normal: Vector3; offset: number; cells: { x: number; z: number; hit: RoofHit }[] }>()
  for (let c = 0; c < cols; c++) {
    for (let r = 0; r < rows; r++) {
      const x = x0 + c * pitch
      const z = z0 + r * pitch
      if (Math.abs(x) > hw || Math.abs(z) > hd) continue
      const hit = cast(x, z)
      if (!hit || hit.normal.y < 0.35) continue
      const offset = hit.normal.dot(hit.point)
      const key = `${hit.normal.toArray().map((n) => Math.round(n * 20)).join()}|${Math.round(offset / 0.02)}`
      const plane = planes.get(key) ?? { normal: hit.normal, offset, cells: [] }
      plane.cells.push({ x, z, hit })
      planes.set(key, plane)
    }
  }

  const facing = (n: Vector3) => Math.max(0, (n.x + n.z) / Math.SQRT2)
  const best = [...planes.values()].sort((a, b) => {
    const score = (p: typeof a) => p.cells.length * (1 + 0.6 * facing(p.normal)) * (0.5 + (0.5 * p.cells[0].hit.point.y) / size.y)
    return score(b) - score(a)
  })[0]
  if (!best) return { panels: [], frames: [] }

  const onPlane = (hit: RoofHit | null) =>
    hit != null && hit.normal.dot(best.normal) > 0.995 && Math.abs(best.normal.dot(hit.point) - best.offset) < 0.012
  const flat = best.normal.y > 0.98
  const tilt = (20 * Math.PI) / 180
  const panels: Matrix4[] = []
  const frames: Matrix4[] = []
  const edge = pitch * 0.46

  for (const { x, z, hit } of best.cells) {
    const corners = [
      cast(x - edge, z - edge),
      cast(x + edge, z - edge),
      cast(x + edge, z + edge),
      cast(x - edge, z + edge),
    ]
    if (!corners.every(onPlane)) continue

    if (flat) {
      const depth = pitch * 0.7
      const rotation = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), tilt)
      const centre = new Vector3(x, hit.point.y + Math.sin(tilt) * (depth / 2) + 0.012, z)
      panels.push(new Matrix4().compose(centre, rotation, new Vector3(pitch * 0.9, 0.008, depth)))
      frames.push(new Matrix4().compose(centre.clone().add(new Vector3(0, -0.006, 0)), rotation, new Vector3(pitch * 0.94, 0.006, depth + 0.012)))
    } else {
      // Local x along the roof's horizontal edge, y = roof normal, z down the slope.
      const n = best.normal
      const along = new Vector3().crossVectors(n, UP).normalize()
      const slope = new Vector3().crossVectors(along, n).normalize()
      const rotation = new Quaternion().setFromRotationMatrix(new Matrix4().makeBasis(along, n, slope))
      const lengthOnSlope = (pitch * 0.9) / n.y
      const centre = hit.point.clone().addScaledVector(n, 0.014)
      panels.push(new Matrix4().compose(centre, rotation, new Vector3(pitch * 0.9, 0.008, lengthOnSlope)))
      frames.push(
        new Matrix4().compose(hit.point.clone().addScaledVector(n, 0.006), rotation, new Vector3(pitch * 0.94, 0.006, lengthOnSlope + 0.012))
      )
    }
  }
  return { panels, frames }
}

/** Dark cell texture with a light grid, drawn once and shared by all arrays. */
let cellTexture: CanvasTexture | null = null
function pvCellTexture(): CanvasTexture {
  if (cellTexture) return cellTexture
  const canvas = document.createElement('canvas')
  canvas.width = 64
  canvas.height = 96
  const ctx = canvas.getContext('2d')!
  ctx.fillStyle = new Color(PALETTE.pvCell).getStyle()
  ctx.fillRect(0, 0, 64, 96)
  ctx.strokeStyle = new Color(PALETTE.pvLine).getStyle()
  ctx.lineWidth = 2
  for (let x = 0; x <= 64; x += 16) ctx.strokeRect(x, -1, 0, 98)
  for (let y = 0; y <= 96; y += 16) ctx.strokeRect(-1, y, 66, 0)
  cellTexture = new CanvasTexture(canvas)
  cellTexture.colorSpace = SRGBColorSpace
  return cellTexture
}

const UNIT_BOX = new BoxGeometry(1, 1, 1)

export function RoofPvArray({ plan }: { plan: RoofPvPlan }) {
  const m = useMaterials(['pvCell', 'pvFrame'])
  return (
    <group>
      <Instances geometry={UNIT_BOX} material={m.pvFrame} matrices={plan.frames} receiveShadow />
      <Instances geometry={UNIT_BOX} material={m.pvCell} matrices={plan.panels} />
    </group>
  )
}
