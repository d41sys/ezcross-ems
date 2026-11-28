'use client'

import { useState } from 'react'
import type { DemoSite } from '@/types/demo'
import { demoCountry } from './demo-countries'

interface Props {
  sites: DemoSite[]
  /** Controlled highlight (e.g. from a hovered site card). Omit to let the map track its own hover. */
  activeId?: number | null
  onActiveChange?: (siteId: number | null) => void
}

// Linear projection: lng 2→20, lat 48→60
function project(lat: number, lng: number): { x: number; y: number } {
  const x = ((lng - 2) / (20 - 2)) * 480
  const y = ((60 - lat) / (60 - 48)) * 340
  return { x: Math.round(x), y: Math.round(y) }
}

// Token colours go through `style`: SVG presentation attributes don't resolve var().
const LAND_STYLE = { fill: 'var(--surface-200)', stroke: 'var(--border-strong)' }

export function DemoEuropeMap({ sites, activeId, onActiveChange }: Props) {
  const [ownHover, setOwnHover] = useState<number | null>(null)
  const hovered = activeId !== undefined ? activeId : ownHover
  const setHovered = (id: number | null) => {
    setOwnHover(id)
    onActiveChange?.(id)
  }

  return (
    <div className="relative w-full select-none">
      <svg
        viewBox="0 -20 480 360"
        className="h-auto w-full"
        role="img"
        aria-label="Map of EU demo sites"
      >
        {/* Sea */}
        <rect y="-20" width="480" height="360" rx="8" style={{ fill: 'var(--surface-subtle)' }} />

        {/* ── Country outlines ── */}

        {/* Netherlands */}
        <path
          d="M 168 148 L 178 138 L 192 132 L 200 128 L 208 133 L 212 142
             L 206 155 L 195 162 L 182 165 L 170 160 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Belgium */}
        <path
          d="M 140 168 L 168 160 L 182 165 L 185 180 L 175 192 L 150 195
             L 132 185 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Luxembourg (tiny) */}
        <path
          d="M 175 192 L 185 188 L 188 200 L 178 202 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Germany (simplified western portion) */}
        <path
          d="M 212 142 L 240 135 L 260 145 L 268 170 L 252 195 L 230 210
             L 210 205 L 195 195 L 188 200 L 185 180 L 195 162 L 206 155 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* France (NE corner) */}
        <path
          d="M 130 200 L 150 195 L 175 192 L 188 200 L 195 215 L 180 240
             L 150 250 L 118 235 L 108 210 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Denmark */}
        <path
          d="M 222 95 L 240 88 L 252 96 L 248 110 L 235 118 L 222 112 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Sweden (southern tip) */}
        <path
          d="M 285 15 L 310 10 L 340 22 L 355 50 L 348 85 L 330 105 L 308 115
             L 288 108 L 272 88 L 270 60 L 278 35 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Norway (small sliver) */}
        <path
          d="M 258 12 L 285 15 L 278 35 L 260 40 L 248 28 Z"
          strokeWidth="1" style={LAND_STYLE}
        />
        {/* Jutland / Denmark mainland */}
        <path
          d="M 236 58 L 248 50 L 260 58 L 262 78 L 252 96 L 240 88 L 234 75 Z"
          strokeWidth="1" style={LAND_STYLE}
        />

        {/* ── Site markers ── */}
        {sites.map((site) => {
          const { x, y } = project(site.latitude, site.longitude)
          const color = demoCountry(site.country)?.color ?? 'var(--text-muted)'
          const isHovered = hovered === site.id

          return (
            <g
              key={site.id}
              onMouseEnter={() => setHovered(site.id)}
              onMouseLeave={() => setHovered(null)}
              className="cursor-pointer"
            >
              <title>{site.name} — {site.city}</title>

              {/* Ping ring */}
              <circle
                cx={x} cy={y} r={isHovered ? 20 : 14}
                opacity={0}
                className="motion-reduce:hidden"
                style={{
                  fill: color,
                  transformOrigin: `${x}px ${y}px`,
                  animation: `marker-ping ${isHovered ? '1s' : '2s'} ease-out infinite`,
                }}
              />

              {/* Halo when highlighted */}
              {isHovered && <circle cx={x} cy={y} r={16} opacity={0.2} style={{ fill: color }} />}

              {/* Pin */}
              <circle
                cx={x} cy={y}
                r={isHovered ? 10 : 8}
                strokeWidth={isHovered ? 2.5 : 2}
                style={{ fill: color, stroke: 'var(--surface-bg)', transition: 'r 0.2s ease, stroke-width 0.2s ease' }}
              />
              <circle cx={x} cy={y} r={isHovered ? 3.5 : 2.5} style={{ fill: 'var(--surface-bg)', transition: 'r 0.2s ease' }} />

              {/* City label */}
              <text
                x={x}
                y={y + (isHovered ? 28 : 24)}
                textAnchor="middle"
                fontSize={isHovered ? 10 : 9}
                fontWeight="600"
                style={{ fill: isHovered ? 'var(--text-default)' : 'var(--text-soft)', pointerEvents: 'none' }}
              >
                {site.city}
              </text>
            </g>
          )
        })}

        {/* Tooltip for the highlighted site */}
        {hovered !== null && (() => {
          const site = sites.find((s) => s.id === hovered)
          if (!site) return null
          const { x, y } = project(site.latitude, site.longitude)
          const kpiLine = site.kpis ? `${site.kpis.flexibility_mw} MW flex · ${site.kpis.self_consumption}% self-use` : ''
          const width = Math.max(132, site.name.length * 6, kpiLine.length * 5.6) + 24
          const tx = Math.min(Math.max(x - width / 2, 4), 476 - width)
          const ty = y - 76 < -16 ? y + 34 : y - 76

          return (
            <g pointerEvents="none">
              <rect x={tx} y={ty} width={width} height={56} rx={8} strokeWidth="1"
                style={{ fill: 'var(--surface-bg)', stroke: 'var(--border-default)' }} />
              <text x={tx + 12} y={ty + 18} fontSize="10" fontWeight="600" style={{ fill: 'var(--text-default)' }}>{site.name}</text>
              <text x={tx + 12} y={ty + 32} fontSize="9" style={{ fill: 'var(--text-muted)' }}>{site.city}</text>
              {kpiLine && (
                <text x={tx + 12} y={ty + 46} fontSize="9" fontWeight="500" style={{ fill: 'var(--text-soft)', fontFamily: 'var(--font-mono)', fontVariantNumeric: 'tabular-nums' }}>
                  {kpiLine}
                </text>
              )}
            </g>
          )
        })()}
      </svg>
    </div>
  )
}
