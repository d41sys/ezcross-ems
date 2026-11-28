'use client'

/**
 * Experiments v2 — inline locator map (spec §12).
 *
 * The spec's iframe + CDN-d3 delivery is impossible here: the app's CSP sets
 * `frame-src 'none'` and allows no third-party connect-src. Spec §12 itself
 * pre-authorises the substitution: "A React + d3 component rendering inline
 * would avoid the iframe entirely and is a reasonable substitution."
 *
 * Implementation: d3-geo Mercator fit to a MultiPoint of [[1,49],[15,61]]
 * (the same fixed NL/BE/SE window), rendering world-atlas countries-110m
 * vendored at /experiments/countries-110m.json (same-origin fetch — CSP-clean).
 * Colors are token-driven, so dark mode follows the app automatically.
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { geoMercator, geoPath, type ExtendedFeatureCollection } from 'd3-geo'
import { feature } from 'topojson-client'

import { SITE_COORDS, type SiteId } from '@/lib/experiments/fixtures'

interface SitePin {
  id: SiteId
  name: string
  x: number
  y: number
}

const SITE_NAMES: Record<SiteId, string> = {
  innova: 'Innova',
  befo: 'Befo',
  house: 'Three HH',
  cth: 'CTH',
  bengt: 'Bengtsfors',
  thor: 'Open Thor',
}

/** Fixed window — spec §12: fit to [[1,49],[15,61]], not to the data. */
const WINDOW: [number, number][] = [
  [1, 49],
  [15, 61],
]

const PIN_LABEL_OFFSET = 10

export function LocatorMap({ active, height = 150 }: { active: SiteId; height?: number }) {
  const [countries, setCountries] = useState<ExtendedFeatureCollection | null>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(300)

  useEffect(() => {
    let cancelled = false
    fetch('/experiments/countries-110m.json')
      .then((r) => r.json())
      .then((topo: Parameters<typeof feature>[0]) => {
        if (cancelled) return
        setCountries(feature(topo, topo.objects.countries) as unknown as ExtendedFeatureCollection)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    if (el.clientWidth >= 40) setWidth(el.clientWidth)
    const ro = new ResizeObserver(([entry]) => {
      const w = Math.round(entry.contentRect.width)
      if (w >= 40) setWidth(w)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const { paths, pins } = useMemo(() => {
    if (!countries || width < 40) return { paths: [] as { d: string; key: string }[], pins: [] as SitePin[] }
    const projection = geoMercator().fitExtent(
      [
        [6, 6],
        [width - 6, height - 6],
      ],
      { type: 'MultiPoint', coordinates: WINDOW } as never,
    )
    const path = geoPath(projection)
    const paths = (countries.features as never[]).map((f, i) => ({
      d: path(f as never) ?? '',
      key: `c${i}`,
    }))
    const pins: SitePin[] = (Object.keys(SITE_COORDS) as SiteId[]).map((id) => {
      const [lon, lat] = SITE_COORDS[id]
      const [x, y] = projection([lon, lat]) ?? [0, 0]
      return { id, name: SITE_NAMES[id], x, y }
    })
    return { paths, pins }
  }, [countries, width, height])

  return (
    <div ref={wrapRef} className="w-full" data-testid="locator-map" role="img" aria-label={`Map of demonstration environments, ${SITE_NAMES[active]} selected`}>
      <svg width="100%" height={height} viewBox={`0 0 ${Math.max(width, 40)} ${height}`} className="block">
        {/* Sea / Ocean background: soft blue (user rule #6) */}
        <rect width="100%" height={height} fill="color-mix(in srgb, var(--status-blue) 14%, var(--surface-bg))" />
        {paths.map(({ d, key }) => (
          <path
            key={key}
            d={d}
            fill="var(--surface-bg)"
            stroke="var(--border-strong)"
            strokeWidth={0.6}
          />
        ))}
        {pins.map((p) =>
          p.x ? (
            <g key={p.id}>
              <circle
                cx={p.x}
                cy={p.y}
                r={p.id === active ? 6 : 3.5}
                fill={p.id === active ? 'var(--interactive-primary-bg)' : 'var(--text-muted)'}
                stroke="var(--surface-canvas)"
                strokeWidth={p.id === active ? 2 : 1}
              />
              {p.id === active && (
                <text
                  x={p.x + PIN_LABEL_OFFSET}
                  y={p.y + 4}
                  fontSize={12}
                  fontWeight={700}
                  fill="var(--text-default)"
                  style={{ fontFamily: 'var(--font-sans)' }}
                >
                  {p.name}
                </text>
              )}
            </g>
          ) : null,
        )}
      </svg>
    </div>
  )
}
