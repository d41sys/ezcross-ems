'use client'

import Image from 'next/image'
import { Component, Suspense, lazy, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Badge, Button, Card, Skeleton, Text } from '@/components/ui'
import type { Asset } from '@/lib/api/environments'
import { cn } from '@/lib/utils'
import { modelPreviewUrl, pickBuildingModel } from './building-models'
import type { AssetAnchor } from './building-scene'
import { SITE_ASSET_META, buildSiteAssets, describeSiteAsset, siteAssetFigures, type SiteAsset } from './site-assets'

// three.js + react-three-fiber load only when a preview actually mounts.
const BuildingScene = lazy(() => import('./building-scene'))

export interface BuildingPreviewProps {
  /** Building type (RESIDENTIAL, OFFICE, …); picks the kit model together with `floors`. */
  buildingType?: string | null
  floors?: number | null
  /** The building's assets; each becomes its own object next to or on the building. Overrides the `has*` flags. */
  assets?: readonly Asset[]
  hasPV?: boolean
  hasBattery?: boolean
  hasHP?: boolean
  hasEV?: boolean
  hasBoiler?: boolean
  /** Shows the grid connection (transmission pylon). */
  gridConnected?: boolean
  /** Accessible, keyboard-operable list of the assets under the scene. */
  showAssetList?: boolean
  /** Extra classes for the asset list row (e.g. padding when the scene runs edge to edge). */
  listClassName?: string
  /** Drag to orbit. */
  interactive?: boolean
  autoRotate?: boolean
  className?: string
}

/** `checking` probes WebGL before any three.js code is requested. */
type PreviewState = 'checking' | 'loading' | 'ready' | 'fallback'

/** Leaving an asset waits this long so moving onto a neighbour does not flicker the card. */
const HOVER_LEAVE_MS = 120
/** Gap between the card and the asset, and minimum inset from the canvas edges (px). */
const CARD_OFFSET = 12
const CARD_INSET = 8
/** Pre-rendered fallback pictures (public/models/buildings/previews) are square, this many px. */
const PREVIEW_SIZE = 300

class SceneBoundary extends Component<{ onError: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  componentDidCatch() {
    this.props.onError()
  }
  render() {
    return this.state.failed ? null : this.props.children
  }
}

/**
 * Hover card for the active asset. Sits above the asset, flips below when there
 * is no room, and is clamped inside the canvas so it is never cut off.
 */
function AssetHoverCard({ asset, anchor }: { asset: SiteAsset; anchor: AssetAnchor }) {
  const ref = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null)
  const meta = SITE_ASSET_META[asset.kind]
  const figures = siteAssetFigures(asset)

  useLayoutEffect(() => {
    const card = ref.current
    const frame = card?.offsetParent as HTMLElement | null
    if (!card || !frame) return
    const { offsetWidth: w, offsetHeight: h } = card
    const maxLeft = frame.clientWidth - w - CARD_INSET
    const maxTop = frame.clientHeight - h - CARD_INSET
    const left = Math.max(CARD_INSET, Math.min(maxLeft, anchor.x - w / 2))
    const above = anchor.y - h - CARD_OFFSET
    const top = above >= CARD_INSET ? above : Math.min(maxTop, anchor.y + CARD_OFFSET)
    setPosition({ left, top: Math.max(CARD_INSET, top) })
  }, [anchor.x, anchor.y, asset])

  return (
    <Card
      ref={ref}
      rounded="md"
      aria-hidden
      data-testid="building-asset-card"
      className={cn('pointer-events-none absolute z-10 flex w-60 flex-col gap-2 p-3', position ? 'visible' : 'invisible')}
      style={position ?? { left: 0, top: 0 }}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <meta.icon aria-hidden className="mt-0.5 size-4 shrink-0 text-(--text-soft)" />
          <div className="flex min-w-0 flex-col">
            <Text size="sm" weight="semibold" leading="snug" className="line-clamp-2">
              {asset.name}
            </Text>
            {asset.name === meta.label ? null : (
              <Text size="xs" tone="muted" truncate>
                {meta.label}
              </Text>
            )}
          </div>
        </div>
        <Badge variant={meta.carrier === 'heat' ? 'danger' : 'success'} size="xs">
          {meta.carrier === 'heat' ? 'Heat' : 'Electricity'}
        </Badge>
      </div>
      {figures.length > 0 ? (
        <div className="grid grid-cols-2 gap-x-3 gap-y-1.5">
          {figures.map((figure) => (
            <div key={figure.label} className="flex flex-col gap-0.5">
              <Text variant="eyebrow">{figure.label}</Text>
              <Text size="sm" mono weight="medium">
                {figure.value}
              </Text>
            </div>
          ))}
        </div>
      ) : null}
    </Card>
  )
}

/**
 * 3D site preview: a Kenney (CC0) building with each energy asset as its own
 * object — PV on the roof, heat pump, battery and EV charger against the walls,
 * a transmission pylon for the grid. Hovering an asset (in the scene or the
 * list below) highlights it and shows its figures. Falls back to a
 * pre-rendered image when WebGL is unavailable.
 */
export const BuildingPreview = memo(function BuildingPreview({
  buildingType,
  floors,
  assets,
  hasPV = false,
  hasBattery = false,
  hasHP = false,
  hasEV = false,
  hasBoiler = false,
  gridConnected = true,
  showAssetList = true,
  listClassName,
  interactive = true,
  autoRotate = false,
  className,
}: BuildingPreviewProps) {
  const building = pickBuildingModel({ buildingType, floors })
  const siteAssets = useMemo(
    () => buildSiteAssets({ assets, hasPV, hasBattery, hasHP, hasEV, hasBoiler, gridConnected }),
    [assets, hasPV, hasBattery, hasHP, hasEV, hasBoiler, gridConnected]
  )
  const [state, setState] = useState<PreviewState>('checking')
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [pinnedId, setPinnedId] = useState<string | null>(null)
  const [anchor, setAnchor] = useState<AssetAnchor | null>(null)
  const leaveTimer = useRef<number | undefined>(undefined)
  const activeId = hoveredId ?? pinnedId
  const activeAsset = siteAssets.find((asset) => asset.id === activeId) ?? null
  const handleReady = useCallback(() => setState('ready'), [])
  const handleError = useCallback(() => setState('fallback'), [])
  const togglePinned = useCallback((id: string) => setPinnedId((current) => (current === id ? null : id)), [])
  const clearPinned = useCallback(() => setPinnedId(null), [])
  const handleHover = useCallback((id: string, over: boolean) => {
    window.clearTimeout(leaveTimer.current)
    if (over) setHoveredId(id)
    else leaveTimer.current = window.setTimeout(() => setHoveredId((current) => (current === id ? null : current)), HOVER_LEAVE_MS)
  }, [])
  /** Pointer left the pane, the page scrolled or the window lost focus: the hover card goes, a pinned card stays. */
  const clearHover = useCallback(() => {
    window.clearTimeout(leaveTimer.current)
    setHoveredId(null)
  }, [])

  useEffect(() => () => window.clearTimeout(leaveTimer.current), [])

  useEffect(() => {
    window.addEventListener('blur', clearHover)
    window.addEventListener('scroll', clearHover, { capture: true, passive: true })
    return () => {
      window.removeEventListener('blur', clearHover)
      window.removeEventListener('scroll', clearHover, { capture: true })
    }
  }, [clearHover])

  // Escape unpins first; the key does not reach the dialog, so a second Escape closes it.
  useEffect(() => {
    if (!pinnedId) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.stopPropagation()
      setPinnedId(null)
    }
    window.addEventListener('keydown', onKeyDown, { capture: true })
    return () => window.removeEventListener('keydown', onKeyDown, { capture: true })
  }, [pinnedId])

  useEffect(() => {
    let cancelled = false
    let webGl = false
    try {
      const probe = document.createElement('canvas')
      webGl = Boolean(probe.getContext('webgl2') ?? probe.getContext('webgl'))
    } catch {
      // Treated as no WebGL.
    }
    queueMicrotask(() => {
      if (!cancelled) setState(webGl ? 'loading' : 'fallback')
    })
    return () => {
      cancelled = true
    }
  }, [])

  const assetNames = siteAssets.map((a) => SITE_ASSET_META[a.kind].label.toLowerCase())

  return (
    <div className={cn('flex min-h-0 flex-col', className)}>
      <div
        role="img"
        aria-label={`3D preview of a ${(buildingType ?? 'building').toLowerCase()} building${assetNames.length ? ` with ${assetNames.join(', ')}` : ''}`}
        data-state={state}
        data-testid="building-preview"
        className={cn('relative min-h-40 flex-1 overflow-hidden', interactive && state === 'ready' && 'cursor-grab active:cursor-grabbing')}
        onPointerLeave={(event) => {
          clearHover()
          // The scene sets a pointer cursor on its canvas; a fast exit can skip the asset's pointer-out.
          event.currentTarget.querySelector('canvas')?.style.removeProperty('cursor')
        }}
      >
        {state === 'fallback' ? (
          <Image
            src={modelPreviewUrl(building)}
            alt=""
            width={PREVIEW_SIZE}
            height={PREVIEW_SIZE}
            onError={(event) => {
              event.currentTarget.hidden = true
            }}
            className="size-full object-contain"
          />
        ) : state !== 'checking' ? (
          <SceneBoundary onError={handleError}>
            <Suspense fallback={null}>
              <div className={cn('absolute inset-0 transition-opacity duration-300', state === 'ready' ? 'opacity-100' : 'opacity-0')}>
                <BuildingScene
                  building={building}
                  assets={siteAssets}
                  activeId={activeId}
                  onHover={handleHover}
                  onSelect={togglePinned}
                  onDeselect={clearPinned}
                  onAnchor={setAnchor}
                  interactive={interactive}
                  autoRotate={autoRotate}
                  onReady={handleReady}
                />
              </div>
            </Suspense>
          </SceneBoundary>
        ) : null}

        {state === 'ready' && activeAsset && anchor ? <AssetHoverCard asset={activeAsset} anchor={anchor} /> : null}

        {(state === 'checking' || state === 'loading') && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3" data-testid="building-preview-skeleton">
            <Skeleton className="h-2/5 w-1/3" />
            <Skeleton variant="pill" className="h-3 w-1/2" animation="pulse" />
          </div>
        )}
      </div>

      {showAssetList && siteAssets.length > 0 ? (
        <div role="list" aria-label="Site energy assets" className={cn('flex flex-wrap gap-1.5 pt-3', listClassName)} data-testid="building-asset-list">
          {siteAssets.map((asset) => {
            const meta = SITE_ASSET_META[asset.kind]
            return (
              <div role="listitem" key={asset.id}>
                <Button
                  type="button"
                  variant="bare"
                  size="bare"
                  aria-pressed={asset.id === pinnedId}
                  aria-label={describeSiteAsset(asset)}
                  onMouseEnter={() => handleHover(asset.id, true)}
                  onMouseLeave={() => handleHover(asset.id, false)}
                  onFocus={() => handleHover(asset.id, true)}
                  onBlur={() => handleHover(asset.id, false)}
                  onClick={() => togglePinned(asset.id)}
                  className={cn(
                    'flex items-center gap-1.5 rounded-md px-2 py-1 whitespace-nowrap',
                    asset.id === activeId ? 'bg-(--interactive-selected-bg)' : 'bg-(--surface-bg) hover:bg-(--surface-hover)'
                  )}
                >
                  <span
                    aria-hidden
                    className={cn('size-1.5 shrink-0 rounded-full', meta.carrier === 'heat' ? 'bg-(--danger-solid)' : 'bg-(--success-solid)')}
                  />
                  <meta.icon aria-hidden className="size-3.5 shrink-0 text-(--text-soft)" />
                  <Text size="xs" weight="medium">
                    {meta.short}
                  </Text>
                </Button>
              </div>
            )
          })}
        </div>
      ) : null}
    </div>
  )
})
