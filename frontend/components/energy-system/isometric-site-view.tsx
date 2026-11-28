'use client'

import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { Maximize, Minus, Plus } from 'lucide-react'
import { Button } from '@/components/ui'
import { cn } from '@/lib/utils'
import type { Asset, Building, LEC } from '@/lib/api'
import type { GridCanvasState } from '@/types/environment-metadata'

export interface IsometricSiteViewProps {
  buildings: Building[]
  assets: Asset[]
  lecs: LEC[]
  gridCanvasState: GridCanvasState
  selectedNodeId: string | null
  onNodeSelect: (nodeId: string) => void
  className?: string
}

// ── Look: the workbench tokens, nothing else ────────────────────────────────
const BG = 'var(--surface-bg, #fff)'
const SUBTLE = 'var(--surface-subtle, #f5f5f6)'
const INK = 'var(--text-default, #18181a)'
const MUTED = 'var(--text-muted, #6e6e73)'
const SOLAR = 'var(--accent-solar, #f2c94c)'
const GREEN = 'var(--interactive-primary-bg, #0b6e3b)'
const FOCUS = 'var(--focus-ring, var(--interactive-primary-bg, #0b6e3b))'
const mix = (colour: string, pct: number, base = BG) => `color-mix(in srgb, ${colour} ${pct}%, ${base})`

type Kind = 'building' | 'pv' | 'battery' | 'unit' | 'trafo'
interface Palette { front: string; right: string; top: string; edge: string }
const NEUTRAL: Palette = { front: mix(INK, 4), right: mix(INK, 12), top: BG, edge: mix(INK, 28) }
const PALETTES: Record<Kind, Palette> = {
  building: NEUTRAL,
  unit: NEUTRAL,
  trafo: NEUTRAL,
  battery: { ...NEUTRAL, top: mix(GREEN, 12) },
  pv: { front: mix(SOLAR, 45), right: mix(SOLAR, 62), top: mix(SOLAR, 80), edge: mix(SOLAR, 70, mix(INK, 30)) },
}
const PLATE_EDGE = mix(INK, 20)

// ── Scene model (world units, no pixels) ────────────────────────────────────
type Pt = [number, number]
/** World (x right-down, y left-down, z up) to pixels at `u` pixels per unit. */
const project = (u: number, x: number, y: number, z = 0): Pt => [(x - y) * u * 0.866, (x + y) * u * 0.5 - z * u]
interface Box { x: number; y: number; w: number; d: number; h: number }
/** Roof shape tells the building type: flat with a parapet (office), pitched (residential), plain (anything else). */
type Roof = 'flat' | 'pitched' | 'plain'
interface Item { key: string; kind: Kind; box: Box; owner: number | null; roof?: Roof; extra?: number }
interface Pad { key: string; x: number; y: number; w: number; d: number }
interface Label { key: string; text: string; at: [number, number, number]; lift: number; owner: number | null; kind: 'building' | 'trafo' | 'asset' }
interface Line { key: string; pts: Pt[]; kind: 'lec' | 'edge'; dots: Pt[] }
interface Site { id: number; box: Box; top: number; hull: Box; aria: string; items: Item[] }
/** One thing drawn in depth order: a building with its assets, or a transformer. */
interface Entry { box: Box; site?: Site; trafo?: { item: Item; labelKey: string } }
interface Scene { entries: Entry[]; pads: Pad[]; labels: Label[]; lines: Line[]; plate: Box; bounds: { x0: number; x1: number; y0: number; y1: number } }

const GAP = 0.6 // between things of one building
const SEPARATION = 2 // between buildings with their assets
const PV_TILE = { w: 1.2, d: 0.7, h: 0.12, step: 0.2 }
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))
const fmt = (n: number) => n.toLocaleString('en-GB', { maximumFractionDigits: 1 })
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
const short = (s: string, max = 24) => (s.length > max ? `${s.slice(0, max - 1)}…` : s)

function assetText(a: Asset): string {
  switch (a.asset_type) {
    case 'SOLAR_PV':
      return `PV ${fmt(a.capacity_kw)} kW`
    case 'BATTERY':
      return a.storage_kwh != null ? `BESS ${fmt(a.storage_kwh)} kWh` : `BESS ${fmt(a.capacity_kw)} kW`
    case 'HEAT_PUMP':
      return `HP ${fmt(a.capacity_kw)} kW`
    default:
      return short(a.name, 18)
  }
}

const roofOf = (type: string): Roof => {
  const t = type.toUpperCase()
  return t === 'OFFICE' ? 'flat' : t === 'RESIDENTIAL' ? 'pitched' : 'plain'
}

interface RowItem { asset: Asset; kind: 'pv' | 'battery' | 'unit'; x: number; w: number; d: number; tiles: number; cols: number }
interface Group {
  b: Building
  assets: Asset[]
  w: number; d: number; h: number // building block
  roof: Roof
  extra: number // roof height above the walls
  gw: number; gd: number // building and assets together
  bx: number // building offset inside the group, in x
  rx: number // asset row offset inside the group, in x
  ox: number; oy: number // world corner of the group
  row: RowItem[]
}

/** The building at the back and all its assets in one row along its front, centred on it. */
function measure(b: Building, assets: Asset[]): Group {
  const side = clamp(Math.sqrt(Math.max(b.floor_area_m2, 0)) / 10, 2, 5)
  const metres = b.height_m && b.height_m > 0 ? b.height_m : Math.max(b.num_floors, 1) * 3
  const w = side * 1.1
  const d = side * 0.9
  const roof = roofOf(b.building_type)
  const maxCols = clamp(Math.floor((w + 1) / (PV_TILE.w + PV_TILE.step)), 2, 6)

  let x = 0
  let rowDepth = 0
  const row = assets.map((asset): RowItem => {
    let item: RowItem
    if (asset.asset_type === 'SOLAR_PV') {
      const tiles = clamp(Math.round(asset.capacity_kw / 12), 2, 12)
      const cols = Math.min(tiles, maxCols)
      const rows = Math.ceil(tiles / cols)
      item = { asset, kind: 'pv', x, tiles, cols, w: cols * (PV_TILE.w + PV_TILE.step) - PV_TILE.step, d: rows * (PV_TILE.d + PV_TILE.step) - PV_TILE.step }
    } else if (asset.asset_type === 'BATTERY') {
      item = { asset, kind: 'battery', x, tiles: 0, cols: 0, w: 3, d: 2 }
    } else {
      item = { asset, kind: 'unit', x, tiles: 0, cols: 0, w: asset.asset_type === 'HEAT_PUMP' ? 1.2 : 1, d: 1 }
    }
    x += item.w + GAP
    rowDepth = Math.max(rowDepth, item.d)
    return item
  })
  const rowLen = row.length ? x - GAP : 0
  const gw = Math.max(w, rowLen)
  return {
    b, assets, w, d, h: clamp(metres / 5, 1, 5), roof,
    extra: roof === 'flat' ? 0.22 : roof === 'pitched' ? d * 0.32 : 0,
    gw, gd: d + (row.length ? GAP + rowDepth : 0),
    bx: (gw - w) / 2, rx: (gw - rowLen) / 2,
    ox: 0, oy: 0, row,
  }
}

/** Canvas positions to world units: scaled just enough that no two groups touch. Unplaced ones go in a row below. */
function place(groups: Group[], state: GridCanvasState) {
  const seen = new Set<string>()
  const placed: { g: Group; p: Pt }[] = []
  const loose: Group[] = []
  for (const g of groups) {
    const raw = state.buildingNodePositions[`building-${g.b.id}`]
    const ok = raw && Number.isFinite(raw.x) && Number.isFinite(raw.y) && !seen.has(`${raw.x},${raw.y}`)
    if (ok) {
      seen.add(`${raw.x},${raw.y}`)
      placed.push({ g, p: [raw.x, raw.y] })
    } else loose.push(g)
  }
  // shortcut: one scale for the whole canvas, so a single close pair spreads the rest; upgrade to per-pair relaxation if real layouts do that
  let s = 0
  for (let i = 0; i < placed.length; i++) {
    for (let j = i + 1; j < placed.length; j++) {
      const a = placed[i]
      const c = placed[j]
      const dx = Math.abs(a.p[0] - c.p[0])
      const dy = Math.abs(a.p[1] - c.p[1])
      const needX = (a.g.gw + c.g.gw) / 2 + SEPARATION
      const needY = (a.g.gd + c.g.gd) / 2 + SEPARATION
      s = Math.max(s, Math.min(dx > 0 ? needX / dx : Infinity, dy > 0 ? needY / dy : Infinity))
    }
  }
  let left = 0
  let bottom = 0
  if (placed.length) {
    const x0 = Math.min(...placed.map(({ p }) => p[0]))
    const y0 = Math.min(...placed.map(({ p }) => p[1]))
    for (const { g, p } of placed) {
      g.ox = (p[0] - x0) * s - g.gw / 2
      g.oy = (p[1] - y0) * s - g.gd / 2
    }
    left = Math.min(...placed.map(({ g }) => g.ox))
    bottom = Math.max(...placed.map(({ g }) => g.oy + g.gd)) + SEPARATION
  }
  let cursor = left
  for (const g of loose) {
    g.ox = cursor
    g.oy = bottom
    cursor += g.gw + SEPARATION
  }
}

// ── Routes: shortest axis-aligned way on the ground that goes around every block, pad and tile ──
/** A spot just outside the middle of a block edge where a cable can start. `near` edges are the two the viewer sees. */
interface Port { at: Pt; dir: number; near: boolean }
const DIRS: Pt[] = [[1, 0], [-1, 0], [0, 1], [0, -1]]
function portsOf({ x, y, w, d }: Box): Port[] {
  const o = 0.3
  return [
    { at: [x + w + o, y + d / 2], dir: 0, near: true },
    { at: [x - o, y + d / 2], dir: 1, near: false },
    { at: [x + w / 2, y + d + o], dir: 2, near: true },
    { at: [x + w / 2, y - o], dir: 3, near: false },
  ]
}

class MinHeap {
  private keys: number[] = []
  private vals: number[] = []
  get size() { return this.keys.length }
  push(k: number, v: number) {
    let i = this.keys.push(k) - 1
    this.vals.push(v)
    while (i > 0) {
      const p = (i - 1) >> 1
      if (this.keys[p] <= k) break
      this.keys[i] = this.keys[p]; this.vals[i] = this.vals[p]
      i = p
    }
    this.keys[i] = k; this.vals[i] = v
  }
  pop(): number {
    const top = this.vals[0]
    const k = this.keys.pop() as number
    const v = this.vals.pop() as number
    const n = this.keys.length
    if (n > 0) {
      let i = 0
      for (;;) {
        let c = 2 * i + 1
        if (c >= n) break
        if (c + 1 < n && this.keys[c + 1] < this.keys[c]) c++
        if (this.keys[c] >= k) break
        this.keys[i] = this.keys[c]; this.vals[i] = this.vals[c]
        i = c
      }
      this.keys[i] = k; this.vals[i] = v
    }
    return top
  }
}

const TURN = 3 // in cells: a bend costs like three steps, so routes stay straight where they can
const HIDDEN_PORT = 40 // in cells: an edge the viewer cannot see costs like forty steps, so the visible edges win unless far worse

function makeGrid(obstacles: Box[]) {
  const pad = 1.5
  const gx0 = Math.min(...obstacles.map((o) => o.x)) - pad
  const gy0 = Math.min(...obstacles.map((o) => o.y)) - pad
  const gx1 = Math.max(...obstacles.map((o) => o.x + o.w)) + pad
  const gy1 = Math.max(...obstacles.map((o) => o.y + o.d)) + pad
  const cell = Math.max(0.25, Math.sqrt(((gx1 - gx0) * (gy1 - gy0)) / 60000))
  const nx = Math.ceil((gx1 - gx0) / cell)
  const ny = Math.ceil((gy1 - gy0) / cell)
  const blocked = new Uint8Array(nx * ny)
  const keep = 0.12
  for (const o of obstacles) {
    const i0 = Math.max(0, Math.ceil((o.x - keep - gx0) / cell - 0.5))
    const i1 = Math.min(nx - 1, Math.floor((o.x + o.w + keep - gx0) / cell - 0.5))
    const j0 = Math.max(0, Math.ceil((o.y - keep - gy0) / cell - 0.5))
    const j1 = Math.min(ny - 1, Math.floor((o.y + o.d + keep - gy0) / cell - 0.5))
    for (let j = j0; j <= j1; j++) for (let i = i0; i <= i1; i++) blocked[j * nx + i] = 1
  }
  const cellOf = ([x, y]: Pt): number => {
    const i = Math.floor((x - gx0) / cell)
    const j = Math.floor((y - gy0) / cell)
    return i < 0 || j < 0 || i >= nx || j >= ny ? -1 : j * nx + i
  }
  const centreOf = (c: number): Pt => [gx0 + ((c % nx) + 0.5) * cell, gy0 + (Math.floor(c / nx) + 0.5) * cell]

  /** From any of the `from` ports to any of the `to` ports. Null when nothing is free. */
  return (from: Port[], to: Port[]): { pts: Pt[]; dots: Pt[] } | null => {
    const goal = new Map<number, Port>()
    for (const p of to) {
      const c = cellOf(p.at)
      if (c >= 0 && !blocked[c]) goal.set(c, p)
    }
    if (!goal.size) return null
    const goalCells = [...goal.keys()].map((c): Pt => [c % nx, Math.floor(c / nx)])
    const h = (c: number) => {
      const i = c % nx
      const j = Math.floor(c / nx)
      let best = Infinity
      for (const [gi, gj] of goalCells) best = Math.min(best, Math.abs(gi - i) + Math.abs(gj - j))
      return best
    }
    const g = new Float32Array(nx * ny * 4).fill(Infinity)
    const parent = new Int32Array(nx * ny * 4).fill(-1)
    const closed = new Uint8Array(nx * ny * 4)
    const heap = new MinHeap()
    const startPort = new Map<number, Port>()
    for (const p of from) {
      const c = cellOf(p.at)
      if (c < 0 || blocked[c]) continue
      const s = c * 4 + p.dir
      g[s] = p.near ? 0 : HIDDEN_PORT
      startPort.set(c, p)
      heap.push(g[s] + h(c), s)
    }
    const total = nx * ny * 4
    let end = -1
    while (heap.size) {
      const s = heap.pop()
      if (s >= total) { end = s - total; break } // a finish that already paid for a hidden port
      if (closed[s]) continue
      closed[s] = 1
      const c = s >> 2
      const dir = s & 3
      const reached = goal.get(c)
      if (reached) {
        if (reached.near) { end = s; break }
        heap.push(g[s] + HIDDEN_PORT, total + s)
        continue
      }
      const i = c % nx
      const j = Math.floor(c / nx)
      for (let nd = 0; nd < 4; nd++) {
        if (nd === (dir ^ 1)) continue
        const ni = i + DIRS[nd][0]
        const nj = j + DIRS[nd][1]
        if (ni < 0 || nj < 0 || ni >= nx || nj >= ny) continue
        const nc = nj * nx + ni
        if (blocked[nc]) continue
        const ns = nc * 4 + nd
        const cost = g[s] + 1 + (nd === dir ? 0 : TURN)
        if (cost < g[ns]) {
          g[ns] = cost
          parent[ns] = s
          heap.push(cost + h(nc), ns)
        }
      }
    }
    if (end < 0) return null
    const cells: number[] = []
    for (let s = end; s >= 0; s = parent[s]) cells.push(s >> 2)
    cells.reverse()
    const pts: Pt[] = []
    for (const c of cells) {
      const p = centreOf(c)
      const a = pts[pts.length - 2]
      const b = pts[pts.length - 1]
      if (a && b && ((a[0] === b[0] && b[0] === p[0]) || (a[1] === b[1] && b[1] === p[1]))) pts[pts.length - 1] = p
      else pts.push(p)
    }
    const dots: Pt[] = []
    if (startPort.get(cells[0])?.near) dots.push(pts[0])
    if (goal.get(cells[cells.length - 1])?.near) dots.push(pts[pts.length - 1])
    return { pts, dots }
  }
}

const overlaps = (a: Box, b: Box, pad = 0) =>
  a.x < b.x + b.w + pad && b.x < a.x + a.w + pad && a.y < b.y + b.d + pad && b.y < a.y + a.d + pad

const MARGIN = 1.2 // the plate reaches this far past everything drawn, on every side

function buildScene(buildings: Building[], assets: Asset[], lecs: LEC[], state: GridCanvasState): Scene | null {
  const gone = new Set(state.deletedNodeIds)
  const shown = buildings.filter((b) => !gone.has(`building-${b.id}`))
  if (!shown.length) return null

  const groups = shown.map((b) => measure(b, assets.filter((a) => a.building_id === b.id)))
  place(groups, state)
  const byId = new Map(groups.map((g) => [g.b.id, g]))
  const hullOf = (g: Group): Box => ({ x: g.ox, y: g.oy, w: g.gw, d: g.gd, h: g.h })
  const blockOf = (g: Group): Box => ({ x: g.ox + g.bx, y: g.oy, w: g.w, d: g.d, h: g.h })
  const centre = (b: Box): Pt => [b.x + b.w / 2, b.y + b.d / 2]

  const pads: Pad[] = []
  const labels: Label[] = []
  const obstacles: Box[] = []
  const sites = new Map<number, Site>()

  for (const g of groups) {
    const { b } = g
    const box = blockOf(g)
    const site: Site = {
      id: b.id,
      box,
      top: box.h + g.extra,
      hull: hullOf(g),
      aria: g.assets.length ? `${b.name}: ${g.assets.map(assetText).join(', ')}` : `${b.name}: no assets`,
      items: [{ key: `b${b.id}`, kind: 'building', box, owner: b.id, roof: g.roof, extra: g.extra }],
    }
    sites.set(b.id, site)
    obstacles.push(box)
    labels.push({ key: `bl${b.id}`, text: short(b.name), at: [box.x + box.w / 2, box.y + box.d / 2, site.top], lift: 16, owner: b.id, kind: 'building' })

    const ry = g.oy + g.d + GAP
    for (const r of g.row) {
      const x = g.ox + g.rx + r.x
      const footprint: Box = { x, y: ry, w: r.w, d: r.d, h: 0 }
      obstacles.push(footprint)
      if (r.kind === 'pv') {
        for (let t = 0; t < r.tiles; t++) {
          site.items.push({
            key: `pv${r.asset.id}-${t}`,
            kind: 'pv',
            owner: b.id,
            box: { x: x + (t % r.cols) * (PV_TILE.w + PV_TILE.step), y: ry + Math.floor(t / r.cols) * (PV_TILE.d + PV_TILE.step), w: PV_TILE.w, d: PV_TILE.d, h: PV_TILE.h },
          })
        }
        labels.push({ key: `al${r.asset.id}`, text: assetText(r.asset), at: [x + r.w / 2, ry + r.d / 2, PV_TILE.h], lift: 18, owner: b.id, kind: 'asset' })
        continue
      }
      let top: Box
      if (r.kind === 'battery') {
        pads.push({ key: `pad${r.asset.id}`, x, y: ry, w: r.w, d: r.d })
        top = { x: x + 0.6, y: ry + 0.5, w: 1.8, d: 1, h: 0.9 }
      } else {
        top = { x, y: ry, w: r.w, d: r.d, h: r.asset.asset_type === 'HEAT_PUMP' ? 0.7 : 0.5 }
      }
      site.items.push({ key: `a${r.asset.id}`, kind: r.kind === 'battery' ? 'battery' : 'unit', box: top, owner: b.id })
      labels.push({ key: `al${r.asset.id}`, text: assetText(r.asset), at: [top.x + top.w / 2, top.y + top.d / 2, top.h], lift: 16, owner: b.id, kind: 'asset' })
    }
    site.items = depthSort(site.items)
  }

  // one transformer per LEC, near the middle of its buildings, clear of every group and inside their outline when there is room
  const trafos: Item[] = []
  const lecMembers: { lec: LEC; members: Group[]; trafo: Box }[] = []
  const hulls = groups.map(hullOf)
  const hx0 = Math.min(...hulls.map((b) => b.x))
  const hy0 = Math.min(...hulls.map((b) => b.y))
  const hx1 = Math.max(...hulls.map((b) => b.x + b.w))
  const hy1 = Math.max(...hulls.map((b) => b.y + b.d))
  for (const lec of lecs) {
    const members = lec.building_ids.map((id) => byId.get(id)).filter((g): g is Group => !!g)
    if (!members.length) continue
    const mid: Pt = [members.reduce((s, g) => s + centre(blockOf(g))[0], 0) / members.length, members.reduce((s, g) => s + centre(blockOf(g))[1], 0) / members.length]
    const spots: Pt[] = []
    for (let dx = -14; dx <= 14; dx++) for (let dy = -14; dy <= 14; dy++) spots.push([mid[0] + dx * 0.5, mid[1] + dy * 0.5])
    spots.sort((a, b) => Math.hypot(a[0] - mid[0], a[1] - mid[1]) - Math.hypot(b[0] - mid[0], b[1] - mid[1]))
    const size = 0.9
    const at = (x: number, y: number): Box => ({ x: x - size / 2, y: y - size / 2, w: size, d: size, h: 0.9 })
    const free = ([x, y]: Pt) => ![...hulls, ...trafos.map((t) => t.box)].some((o) => overlaps(at(x, y), o, 0.45))
    const within = ([x, y]: Pt) => at(x, y).x >= hx0 && at(x, y).x + size <= hx1 && at(x, y).y >= hy0 && at(x, y).y + size <= hy1
    const spot = spots.find((s) => free(s) && within(s)) ?? spots.find(free) ?? mid
    const t = at(spot[0], spot[1])
    trafos.push({ key: `t${lec.id}`, kind: 'trafo', box: t, owner: null })
    obstacles.push(t)
    lecMembers.push({ lec, members, trafo: t })
    labels.push({ key: `tl${lec.id}`, text: `${short(lec.name, 20)} · ${fmt(lec.transformer_capacity_kw)} kW`, at: [spot[0], spot[1], t.h], lift: 18, owner: null, kind: 'trafo' })
  }

  const lines: Line[] = []
  const router = makeGrid(obstacles)
  const connect = (key: string, kind: Line['kind'], a: Box, b: Box) => {
    const pa = portsOf(a)
    const pb = portsOf(b)
    const found = router(pa, pb)
    if (found) {
      lines.push({ key, kind, ...found })
      return
    }
    // shortcut: no free way (a block boxed in by others); draw the straight ground line between the nearest ports
    const [p, q] = pa.flatMap((u) => pb.map((v): [Port, Port] => [u, v])).sort((m, n) => Math.hypot(m[0].at[0] - m[1].at[0], m[0].at[1] - m[1].at[1]) - Math.hypot(n[0].at[0] - n[1].at[0], n[0].at[1] - n[1].at[1]))[0]
    lines.push({ key, kind, pts: [p.at, q.at], dots: [p, q].filter((x) => x.near).map((x) => x.at) })
  }
  for (const { lec, members, trafo } of lecMembers) for (const g of members) connect(`lec${lec.id}-${g.b.id}`, 'lec', blockOf(g), trafo)

  const gonEdges = new Set(state.deletedEdgeIds)
  for (const e of state.customEdges) {
    if (gonEdges.has(e.id) || !e.source.startsWith('building-') || !e.target.startsWith('building-')) continue
    const a = byId.get(Number(e.source.replace('building-', '')))
    const c = byId.get(Number(e.target.replace('building-', '')))
    if (a && c && a !== c) connect(e.id, 'edge', blockOf(a), blockOf(c))
  }

  // the plate is the footprint of what is drawn (blocks, tiles, pads, transformers, routes) plus an even margin
  const tops: Box[] = [...sites.values()].flatMap((s) => s.items.map((i) => ({ ...i.box, h: i.box.h + (i.extra ?? 0) })))
  const drawn: Box[] = [...obstacles, ...tops, ...lines.flatMap((l) => l.pts.map(([x, y]) => ({ x, y, w: 0, d: 0, h: 0 })))]
  const x0 = Math.min(...drawn.map((b) => b.x)) - MARGIN
  const y0 = Math.min(...drawn.map((b) => b.y)) - MARGIN
  const x1 = Math.max(...drawn.map((b) => b.x + b.w)) + MARGIN
  const y1 = Math.max(...drawn.map((b) => b.y + b.d)) + MARGIN
  const plate: Box = { x: x0, y: y0, w: x1 - x0, d: y1 - y0, h: 0 }

  // extent at one pixel per unit: plate corners and every block top
  const corners: [number, number, number][] = [[x0, y0, -0.5], [x1, y0, -0.5], [x0, y1, -0.5], [x1, y1, -0.5], [x0, y0, 0], [x1, y1, 0]]
  for (const { x, y, w, d, h } of [...tops, ...trafos.map((t) => t.box)]) for (const [cx, cy] of [[x, y], [x + w, y + d], [x, y + d], [x + w, y]]) corners.push([cx, cy, h])
  const px = corners.map(([x, y, z]) => project(1, x, y, z))
  const bounds = { x0: Math.min(...px.map((p) => p[0])), x1: Math.max(...px.map((p) => p[0])), y0: Math.min(...px.map((p) => p[1])), y1: Math.max(...px.map((p) => p[1])) }

  const entries: Entry[] = [
    ...[...sites.values()].map((site): Entry => ({ box: site.hull, site })),
    ...trafos.map((item): Entry => ({ box: item.box, trafo: { item, labelKey: `tl${item.key.slice(1)}` } })),
  ]
  return { entries: depthSort(entries), pads, labels, lines, plate, bounds }
}

/** Back to front. A is behind B when they are side by side on one axis and A is nearer the origin on the other. */
function depthSort<T extends { box: Box }>(items: T[]): T[] {
  const n = items.length
  const before: number[][] = items.map(() => [])
  const waiting = items.map(() => 0)
  const eps = 1e-6
  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      const a = items[i].box
      const b = items[j].box
      const xAB = a.x + a.w <= b.x + eps
      const xBA = b.x + b.w <= a.x + eps
      const yAB = a.y + a.d <= b.y + eps
      const yBA = b.y + b.d <= a.y + eps
      let first = -1
      if (!xAB && !xBA && yAB) first = i
      else if (!xAB && !xBA && yBA) first = j
      else if (!yAB && !yBA && xAB) first = i
      else if (!yAB && !yBA && xBA) first = j
      if (first < 0) continue
      const second = first === i ? j : i
      before[first].push(second)
      waiting[second]++
    }
  }
  const key = (it: T) => it.box.x + it.box.w / 2 + it.box.y + it.box.d / 2
  const done: boolean[] = items.map(() => false)
  const out: T[] = []
  for (let k = 0; k < n; k++) {
    let pick = -1
    for (let i = 0; i < n; i++) {
      if (done[i] || waiting[i] > 0) continue
      if (pick < 0 || key(items[i]) < key(items[pick])) pick = i
    }
    if (pick < 0) for (let i = 0; i < n; i++) if (!done[i] && (pick < 0 || key(items[i]) < key(items[pick]))) pick = i // cycle: fall back to the centre sum
    done[pick] = true
    out.push(items[pick])
    for (const s of before[pick]) waiting[s]--
  }
  return out
}

// ── Drawing ─────────────────────────────────────────────────────────────────
const VB_W = 1440
const VB_H = 760
const PAD = 24 // around the pills and the plate, in the viewBox
const LABEL_ROOM = 70 // the pills stand this far above the roofs; used only to pick the scale
const PILL_H = 18
const pillWidth = (text: string) => text.length * 6.5 + 14

const poly = (u: number, list: [number, number, number][]) => list.map(([x, y, z]) => project(u, x, y, z).map((n) => n.toFixed(1)).join(',')).join(' ')
const lineOf = (u: number, list: Pt[]) => list.map(([x, y]) => project(u, x, y, 0.02).map((n) => n.toFixed(1)).join(',')).join(' ')
const footprint = ({ x, y, w, d }: Box, m = 0): [number, number, number][] => [[x - m, y - m, 0], [x + w + m, y - m, 0], [x + w + m, y + d + m, 0], [x - m, y + d + m, 0]]
/** The outline of a box seen from the viewer: the six corners that show. */
const hexagon = ({ x, y, w, d, h }: Box, m = 0): [number, number, number][] => [[x - m, y + d + m, 0], [x + w + m, y + d + m, 0], [x + w + m, y - m, 0], [x + w + m, y - m, h + m], [x - m, y - m, h + m], [x - m, y + d + m, h + m]]

interface Placed extends Label { px: number; py: number }

/** Pixel positions for the pills. Each one steps up until it clears the pills placed before it. */
function placeLabels(labels: Label[], u: number): Placed[] {
  const order = { building: 0, trafo: 1, asset: 2 }
  const taken: { x0: number; x1: number; y0: number; y1: number }[] = []
  return [...labels]
    .sort((a, b) => order[a.kind] - order[b.kind])
    .map((l) => {
      const [px, py] = project(u, ...l.at)
      const half = pillWidth(l.text) / 2 + 3
      // set height first, then below the anchor, then ever higher
      const tries = [l.lift, -(PILL_H + 8), l.lift + PILL_H + 6, l.lift + 2 * (PILL_H + 6), l.lift + 3 * (PILL_H + 6), l.lift + 4 * (PILL_H + 6)]
      const rectAt = (lf: number) => ({ x0: px - half, x1: px + half, y0: py - lf - PILL_H - 3, y1: py - lf + 3 })
      const lift = tries.find((lf) => {
        const r = rectAt(lf)
        return !taken.some((t) => r.x0 < t.x1 && t.x0 < r.x1 && r.y0 < t.y1 && t.y0 < r.y1)
      }) ?? tries[0]
      taken.push(rectAt(lift))
      return { ...l, px, py, lift }
    })
}

function Pill({ x, y, lift, text, selected }: { x: number; y: number; lift: number; text: string; selected: boolean }) {
  const w = pillWidth(text)
  return (
    <g>
      <line x1={x} y1={y} x2={x} y2={y - lift} stroke={selected ? GREEN : INK} strokeWidth={1} pointerEvents="none" />
      <circle cx={x} cy={y} r={2} fill={selected ? GREEN : INK} stroke="none" pointerEvents="none" />
      <rect x={x - w / 2} y={y - lift - PILL_H} width={w} height={PILL_H} rx={5} fill={selected ? GREEN : BG} stroke={selected ? GREEN : mix(INK, 28)} />
      <text x={x} y={y - lift - 5.5} textAnchor="middle" fontSize={11.5} fontWeight={500} fill={selected ? BG : INK} stroke="none">
        {text}
      </text>
    </g>
  )
}

function Block({ u, box, kind, selected }: { u: number; box: Box; kind: Kind; selected: boolean }) {
  const { x, y, w, d, h } = box
  const pal = PALETTES[kind]
  return (
    <g stroke={selected ? GREEN : pal.edge} strokeWidth={selected ? 2 : 1} strokeLinejoin="round">
      <polygon fill={pal.front} points={poly(u, [[x, y + d, 0], [x + w, y + d, 0], [x + w, y + d, h], [x, y + d, h]])} />
      <polygon fill={pal.right} points={poly(u, [[x + w, y, 0], [x + w, y + d, 0], [x + w, y + d, h], [x + w, y, h]])} />
      <polygon fill={pal.top} points={poly(u, [[x, y, h], [x + w, y, h], [x + w, y + d, h], [x, y + d, h]])} />
    </g>
  )
}

/** A building with a roof that tells its type: a flat roof inside a parapet (office) or a gable roof (residential). */
function RoofedBlock({ u, box, roof, extra, selected }: { u: number; box: Box; roof: 'flat' | 'pitched'; extra: number; selected: boolean }) {
  const { x, y, w, d, h } = box
  const pal = NEUTRAL
  const stroke = selected ? GREEN : pal.edge
  if (roof === 'pitched') {
    const m = y + d / 2
    const r = h + extra
    return (
      <g stroke={stroke} strokeWidth={selected ? 2 : 1} strokeLinejoin="round">
        <polygon fill={pal.front} points={poly(u, [[x, y + d, 0], [x + w, y + d, 0], [x + w, y + d, h], [x, y + d, h]])} />
        <polygon fill={pal.right} points={poly(u, [[x + w, y, 0], [x + w, y + d, 0], [x + w, y + d, h], [x + w, m, r], [x + w, y, h]])} />
        <polygon fill={pal.top} points={poly(u, [[x, y + d, h], [x + w, y + d, h], [x + w, m, r], [x, m, r]])} />
      </g>
    )
  }
  const top = h + extra
  const t = 0.2
  const ring = (z: number, inset: number) => [[x + inset, y + inset, z], [x + w - inset, y + inset, z], [x + w - inset, y + d - inset, z], [x + inset, y + d - inset, z]] as [number, number, number][]
  const path = (pts: [number, number, number][]) => `M${poly(u, pts).replace(/ /g, 'L')}Z`
  return (
    <g stroke={stroke} strokeWidth={selected ? 2 : 1} strokeLinejoin="round">
      <polygon fill={mix(INK, 7)} points={poly(u, ring(h, t))} />
      <polygon fill={pal.front} points={poly(u, [[x + t, y + t, h], [x + w - t, y + t, h], [x + w - t, y + t, top], [x + t, y + t, top]])} />
      <polygon fill={pal.right} points={poly(u, [[x + t, y + t, h], [x + t, y + d - t, h], [x + t, y + d - t, top], [x + t, y + t, top]])} />
      <polygon fill={pal.front} points={poly(u, [[x, y + d, 0], [x + w, y + d, 0], [x + w, y + d, top], [x, y + d, top]])} />
      <polygon fill={pal.right} points={poly(u, [[x + w, y, 0], [x + w, y + d, 0], [x + w, y + d, top], [x + w, y, top]])} />
      <path fill={pal.top} fillRule="evenodd" d={`${path(ring(top, 0))}${path(ring(top, t))}`} />
    </g>
  )
}

interface Layout { scene: Scene; u: number; vb: [number, number, number, number] }

function layout(buildings: Building[], assets: Asset[], lecs: LEC[], state: GridCanvasState): Layout | null {
  const scene = buildScene(buildings, assets, lecs, state)
  if (!scene) return null
  const { bounds: b } = scene
  const u = clamp(Math.min((VB_W - 2 * PAD) / (b.x1 - b.x0), (VB_H - 2 * PAD - LABEL_ROOM) / (b.y1 - b.y0)), 12, 40)
  // the viewBox hugs the plate and every pill, centred, and is never smaller than the 1440 x 760 stage so pills keep their size
  let x0 = b.x0 * u
  let x1 = b.x1 * u
  let y0 = b.y0 * u
  let y1 = b.y1 * u
  for (const l of placeLabels(scene.labels, u)) {
    const half = pillWidth(l.text) / 2
    x0 = Math.min(x0, l.px - half)
    x1 = Math.max(x1, l.px + half)
    y0 = Math.min(y0, l.py - l.lift - PILL_H)
    y1 = Math.max(y1, l.py - l.lift)
  }
  const w = Math.max(VB_W, x1 - x0 + 2 * PAD)
  const h = Math.max(VB_H, y1 - y0 + 2 * PAD)
  return { scene, u, vb: [(x0 + x1) / 2 - w / 2, (y0 + y1) / 2 - h / 2, w, h] }
}

// ── Zoom and pan ────────────────────────────────────────────────────────────
// The geometry is re-projected at u * k on every change, not scaled with a transform: strokes stay 1 px,
// dashes and pills keep their size and stay crisp, and the pills are placed again so they never overlap more than at fit.
interface View { k: number; tx: number; ty: number }
const FIT: View = { k: 1, tx: 0, ty: 0 }
const MIN_K = 0.5
const MAX_K = 4
const CLICK_SLOP = 4 // client px: less movement than this is a click, not a pan
const KEY_PAN = 80 // viewBox px per arrow key press
const KEEP_VISIBLE = 80 // viewBox px of the plate that always stay on screen
const ANIMATION_MS = 160

const reducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

const CSS = `
.iso-site-root { outline: none; }
.iso-site-root:focus-visible { outline: 2px solid ${FOCUS}; outline-offset: -2px; }
.iso-site-hit { outline: none; cursor: pointer; }
.iso-site-ring { opacity: 0; }
.iso-site-hit:focus-visible .iso-site-ring { opacity: 1; }
`

export function IsometricSiteView({ buildings, assets, lecs, gridCanvasState, selectedNodeId, onNodeSelect, className }: IsometricSiteViewProps) {
  const hatch = `iso-hatch-${useId().replace(/:/g, '')}`
  const view = useMemo(() => layout(buildings, assets, lecs, gridCanvasState), [buildings, assets, lecs, gridCanvasState])
  const [pan, setPan] = useState<View>(FIT)
  const live = useRef<View>(FIT) // what is on screen
  const aim = useRef<View>(FIT) // where it is heading; rapid button or key presses build on this
  const svgRef = useRef<SVGSVGElement>(null)
  const frame = useRef(0)
  const drag = useRef<{ id: number; x: number; y: number; from: View; active: boolean } | null>(null)
  const dragged = useRef(false)
  const summary = `Site with ${plural(buildings.length, 'building', 'buildings')}, ${plural(assets.length, 'asset', 'assets')} and ${plural(lecs.length, 'local energy community', 'local energy communities')}`

  const viewRef = useRef(view)
  useEffect(() => {
    viewRef.current = view
  }, [view])

  /** Keep the zoom in range and some of the plate on screen. */
  const limit = useCallback((v: View): View => {
    const cur = viewRef.current
    if (!cur) return v
    const k = clamp(v.k, MIN_K, MAX_K)
    const { bounds: b } = cur.scene
    const [vx, vy, vw, vh] = cur.vb
    const bx0 = b.x0 * cur.u * k
    const bx1 = b.x1 * cur.u * k
    const by0 = b.y0 * cur.u * k
    const by1 = b.y1 * cur.u * k
    return {
      k,
      tx: clamp(v.tx, vx + KEEP_VISIBLE - bx1, vx + vw - KEEP_VISIBLE - bx0),
      ty: clamp(v.ty, vy + KEEP_VISIBLE - by1, vy + vh - KEEP_VISIBLE - by0),
    }
  }, [])

  const commit = useCallback((v: View, settled = true) => {
    const next = limit(v)
    live.current = next
    if (settled) aim.current = next
    setPan(next)
  }, [limit])

  const stop = useCallback(() => {
    cancelAnimationFrame(frame.current)
    frame.current = 0
    aim.current = live.current
  }, [])

  const goTo = useCallback((target: View) => {
    stop()
    const to = limit(target)
    if (reducedMotion()) {
      commit(to)
      return
    }
    const from = live.current
    aim.current = to
    const t0 = performance.now()
    const step = (now: number) => {
      const p = clamp((now - t0) / ANIMATION_MS, 0, 1)
      const e = 1 - (1 - p) * (1 - p)
      commit({ k: from.k + (to.k - from.k) * e, tx: from.tx + (to.tx - from.tx) * e, ty: from.ty + (to.ty - from.ty) * e }, p === 1)
      frame.current = p < 1 ? requestAnimationFrame(step) : 0
    }
    frame.current = requestAnimationFrame(step)
  }, [commit, limit, stop])

  /** The view after zooming by `factor` with `c` (viewBox coordinates) staying under the same spot. */
  const zoomed = useCallback((factor: number, c: Pt, from: View = aim.current): View => {
    const k = clamp(from.k * factor, MIN_K, MAX_K)
    const r = k / from.k
    return { k, tx: c[0] - (c[0] - from.tx) * r, ty: c[1] - (c[1] - from.ty) * r }
  }, [])

  const centre = useCallback((): Pt => {
    const vb = viewRef.current?.vb
    return vb ? [vb[0] + vb[2] / 2, vb[1] + vb[3] / 2] : [0, 0]
  }, [])

  /** Client pixels per viewBox unit, and the viewBox point under a client position. */
  const metrics = useCallback(() => {
    const svg = svgRef.current
    const vb = viewRef.current?.vb
    if (!svg || !vb) return null
    const r = svg.getBoundingClientRect()
    const s = Math.min(r.width / vb[2], r.height / vb[3])
    if (!Number.isFinite(s) || s <= 0) return null
    const ox = r.left + (r.width - vb[2] * s) / 2
    const oy = r.top + (r.height - vb[3] * s) / 2
    return { s, at: (cx: number, cy: number): Pt => [vb[0] + (cx - ox) / s, vb[1] + (cy - oy) / s] }
  }, [])

  const mounted = !!view
  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    // not React's onWheel: React registers it as passive, and the page must not scroll or zoom under the gesture
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const m = metrics()
      if (!m) return
      stop()
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY
      commit(zoomed(Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.002)), m.at(e.clientX, e.clientY)))
    }
    svg.addEventListener('wheel', onWheel, { passive: false })
    return () => svg.removeEventListener('wheel', onWheel)
  }, [mounted, metrics, stop, commit, zoomed])

  useEffect(() => stop, [stop])

  const onPointerDown = (e: PointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return
    stop()
    dragged.current = false
    drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, from: live.current, active: false }
  }
  const onPointerMove = (e: PointerEvent<SVGSVGElement>) => {
    const d = drag.current
    if (!d || d.id !== e.pointerId) return
    const dx = e.clientX - d.x
    const dy = e.clientY - d.y
    if (!d.active) {
      if (Math.hypot(dx, dy) < CLICK_SLOP) return
      d.active = true
      dragged.current = true
      e.currentTarget.setPointerCapture(e.pointerId)
      e.currentTarget.style.cursor = 'grabbing'
    }
    const m = metrics()
    if (m) commit({ k: d.from.k, tx: d.from.tx + dx / m.s, ty: d.from.ty + dy / m.s })
  }
  const onPointerEnd = (e: PointerEvent<SVGSVGElement>) => {
    if (drag.current?.id !== e.pointerId) return
    drag.current = null
    e.currentTarget.style.cursor = ''
  }

  const onKeyDown = (e: KeyboardEvent<SVGSVGElement>) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const cur = aim.current
    let next: View | null = null
    if (e.key === '+' || e.key === '=') next = zoomed(1.25, centre())
    else if (e.key === '-' || e.key === '_') next = zoomed(0.8, centre())
    else if (e.key === '0') next = FIT
    else if (e.key === 'ArrowLeft') next = { ...cur, tx: cur.tx + KEY_PAN }
    else if (e.key === 'ArrowRight') next = { ...cur, tx: cur.tx - KEY_PAN }
    else if (e.key === 'ArrowUp') next = { ...cur, ty: cur.ty + KEY_PAN }
    else if (e.key === 'ArrowDown') next = { ...cur, ty: cur.ty - KEY_PAN }
    if (!next) return
    e.preventDefault()
    goTo(next)
  }

  const k = pan.k
  const u = (view?.u ?? 1) * k
  const labels = useMemo(() => (view ? placeLabels(view.scene.labels, u) : []), [view, u])

  if (!view) {
    return <svg viewBox={`0 0 ${VB_W} ${VB_H}`} preserveAspectRatio="xMidYMid meet" className={className} role="group" aria-label={summary} onClick={() => onNodeSelect('')} />
  }

  const { scene, vb } = view
  const select = (id: number) => {
    if (!dragged.current) onNodeSelect(`building-${id}`)
  }
  const { plate: p } = scene
  const side = (z: number): [number, number, number][] => [[p.x, p.y + p.d, 0], [p.x + p.w, p.y + p.d, 0], [p.x + p.w, p.y + p.d, z], [p.x, p.y + p.d, z]]
  const pillOf = (key: string, clickable = false) => {
    const l = labels.find((q) => q.key === key)
    if (!l) return null
    const pill = <Pill key={key} x={l.px} y={l.py} lift={l.lift} text={l.text} selected={l.kind === 'building' && selectedNodeId === `building-${l.owner}`} />
    if (!clickable || l.owner === null) return pill
    const owner = l.owner
    return (
      <g
        key={key}
        pointerEvents="auto"
        style={{ cursor: 'pointer' }}
        onClick={(e) => {
          e.stopPropagation()
          select(owner)
        }}
      >
        {pill}
      </g>
    )
  }

  return (
    <div className={cn('relative size-full', className)}>
      <svg
        ref={svgRef}
        viewBox={vb.map((n) => n.toFixed(1)).join(' ')}
        preserveAspectRatio="xMidYMid meet"
        className="iso-site-root block size-full"
        style={{ touchAction: 'none' }}
        role="group"
        aria-label={summary}
        tabIndex={0}
        onClick={() => {
          if (dragged.current) return
          onNodeSelect('')
        }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerEnd}
        onPointerCancel={onPointerEnd}
        onKeyDown={onKeyDown}
      >
        <style>{CSS}</style>
        <defs>
          <pattern id={hatch} width={6} height={6} patternUnits="userSpaceOnUse">
            <path d="M0 3h6" stroke={GREEN} strokeOpacity={0.3} />
          </pattern>
        </defs>

        <g transform={`translate(${pan.tx.toFixed(2)} ${pan.ty.toFixed(2)})`}>
          {/* the ground: plate, pads, selection halo, solar tiles, routes. Nothing here takes the pointer. */}
          <g aria-hidden="true" pointerEvents="none" strokeLinejoin="round">
            <polygon fill={BG} stroke={PLATE_EDGE} points={poly(u, side(-0.5))} />
            <polygon fill={mix(INK, 12)} stroke={PLATE_EDGE} points={poly(u, [[p.x + p.w, p.y, 0], [p.x + p.w, p.y + p.d, 0], [p.x + p.w, p.y + p.d, -0.5], [p.x + p.w, p.y, -0.5]])} />
            <polygon fill={BG} stroke={PLATE_EDGE} points={poly(u, footprint(p))} />
            <polygon fill={SUBTLE} stroke="none" points={poly(u, footprint({ ...p, x: p.x + 0.5, y: p.y + 0.5, w: p.w - 1, d: p.d - 1 }))} />

            {scene.pads.map((pad) => (
              <g key={pad.key}>
                <polygon fill={mix(GREEN, 10)} stroke="none" points={poly(u, footprint({ ...pad, h: 0 }))} />
                <polygon fill={`url(#${hatch})`} stroke={GREEN} strokeWidth={1.5} strokeDasharray="5 4" points={poly(u, footprint({ ...pad, h: 0 }))} />
              </g>
            ))}
            {scene.entries.filter((e) => e.site && selectedNodeId === `building-${e.site.id}`).map((e) => (
              <polygon key={`sel${e.site?.id}`} fill={mix(GREEN, 10)} stroke={GREEN} strokeWidth={1.5} points={poly(u, footprint(e.site?.box ?? e.box, 0.35))} />
            ))}
            {/* PV tiles lie on the ground; the routes go around them, and the group's hit area below still selects them */}
            {scene.entries.flatMap((e) => e.site?.items.filter((it) => it.kind === 'pv') ?? []).map((it) => (
              <Block key={it.key} u={u} box={it.box} kind="pv" selected={false} />
            ))}

            {scene.lines.map((l) => {
              const colour = l.kind === 'lec' ? GREEN : MUTED
              return (
                <g key={l.key} fill="none" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points={lineOf(u, l.pts)} stroke={BG} strokeWidth={l.kind === 'lec' ? 7 : 5} />
                  <polyline points={lineOf(u, l.pts)} stroke={colour} strokeWidth={l.kind === 'lec' ? 4 : 2} />
                  {l.dots.map(([x, y], i) => (
                    <circle key={i} cx={project(u, x, y)[0]} cy={project(u, x, y)[1]} r={3.5} fill={BG} stroke={colour} strokeWidth={1.5} />
                  ))}
                </g>
              )
            })}
          </g>

          {scene.entries.map(({ site, trafo }) => {
            if (trafo) {
              return (
                <g key={trafo.item.key} aria-hidden="true">
                  <Block u={u} box={trafo.item.box} kind="trafo" selected={false} />
                </g>
              )
            }
            if (!site) return null
            const selected = selectedNodeId === `building-${site.id}`
            return (
              <g
                key={site.id}
                className="iso-site-hit"
                role="button"
                tabIndex={0}
                aria-label={site.aria}
                aria-pressed={selected}
                onClick={(e) => {
                  e.stopPropagation()
                  select(site.id)
                }}
                onKeyDown={(e: KeyboardEvent<SVGGElement>) => {
                  if (e.key !== 'Enter' && e.key !== ' ') return
                  e.preventDefault()
                  e.stopPropagation()
                  onNodeSelect(`building-${site.id}`)
                }}
              >
                {/* clear hit areas over the whole group, so its pads and the gaps between its assets select it too */}
                <polygon fill="transparent" stroke="none" points={poly(u, footprint(site.hull))} />
                <polygon fill="transparent" stroke="none" points={poly(u, hexagon({ ...site.box, h: site.top }))} />
                {site.items.filter((it) => it.kind !== 'pv').map((it) =>
                  it.kind === 'building' && it.roof && it.roof !== 'plain' ? (
                    <RoofedBlock key={it.key} u={u} box={it.box} roof={it.roof} extra={it.extra ?? 0} selected={selected} />
                  ) : (
                    <Block key={it.key} u={u} box={it.box} kind={it.kind} selected={selected && it.kind === 'building'} />
                  ),
                )}
                <polygon className="iso-site-ring" fill="none" stroke={FOCUS} strokeWidth={3} strokeLinejoin="round" pointerEvents="none" points={poly(u, hexagon({ ...site.box, h: site.top }, 0.25))} />
                {/* the pills are drawn on top of everything below; this unseen copy keeps them part of the group for the pointer */}
                <g opacity={0} aria-hidden="true">
                  {labels.filter((l) => l.owner === site.id).map((l) => pillOf(l.key))}
                </g>
              </g>
            )
          })}

          {/* every pill last, so no building hides one; a click on one selects its building */}
          <g aria-hidden="true" pointerEvents="none">
            {labels.map((l) => pillOf(l.key, true))}
          </g>
        </g>
      </svg>

      <div role="group" aria-label="View controls" className="absolute bottom-2.5 right-2.5 z-10 flex flex-col overflow-hidden rounded-[var(--radius-md)] border border-[var(--border-default)] bg-[var(--surface-bg)]">
        <Button variant="ghost" size="icon" className="size-7 rounded-none" aria-label="Zoom in" disabled={k >= MAX_K} onClick={() => goTo(zoomed(1.5, centre()))}>
          <Plus className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="size-7 rounded-none border-t border-[var(--border-subtle)]" aria-label="Zoom out" disabled={k <= MIN_K} onClick={() => goTo(zoomed(1 / 1.5, centre()))}>
          <Minus className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="size-7 rounded-none border-t border-[var(--border-subtle)]" aria-label="Fit view" onClick={() => goTo(FIT)}>
          <Maximize className="size-4" />
        </Button>
      </div>
    </div>
  )
}
