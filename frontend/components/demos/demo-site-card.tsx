import type { LucideIcon } from 'lucide-react'
import { BatteryCharging, Cog, Heater, PlugZap, Sun, UtilityPole, Wind, Zap } from 'lucide-react'
import type { DemoSite } from '@/types/demo'
import { Badge, Card, CardContent, CardHeader, CardStat, CardTitle, Text } from '@/components/ui'
import { formatPower } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import { demoCountry } from './demo-countries'

const ASSET_ICONS: Record<string, { icon: LucideIcon; color: string }> = {
  solar_pv:   { icon: Sun, color: 'text-(--node-pv)' },
  battery:    { icon: BatteryCharging, color: 'text-(--node-bess)' },
  ev_charger: { icon: PlugZap, color: 'text-(--node-elec-demand)' },
  heat_pump:  { icon: Heater, color: 'text-(--node-heat-pump)' },
  chp:        { icon: Zap, color: 'text-(--node-boiler)' },
  wind:       { icon: Wind, color: 'text-(--status-cyan)' },
  grid:       { icon: UtilityPole, color: 'text-(--node-grid)' },
}

interface Props {
  site: DemoSite
  /** Hover/focus reports the site so the map can highlight its pin. */
  onActiveChange?: (siteId: number | null) => void
}

export function DemoSiteCard({ site, onActiveChange }: Props) {
  const country = demoCountry(site.country)

  return (
    <Card
      as="article"
      interactive
      className="flex h-full flex-col"
      onMouseEnter={() => onActiveChange?.(site.id)}
      onMouseLeave={() => onActiveChange?.(null)}
      onFocus={() => onActiveChange?.(site.id)}
      onBlur={() => onActiveChange?.(null)}
    >
      {/* Country accent rule (decorative) */}
      <div aria-hidden="true" className={cn('h-1 w-full shrink-0', country?.fillClass ?? 'bg-(--border-strong)')} />

      <CardHeader
        action={
          <Badge size="sm" variant={country?.badge ?? 'neutral'} mono>
            {site.country}
          </Badge>
        }
      >
        <CardTitle>{site.name}</CardTitle>
        <Text size="sm" tone="soft" truncate>
          {site.city}, {country?.label ?? site.country}
        </Text>
      </CardHeader>

      <CardContent className="flex flex-1 flex-col gap-4">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge size="sm" variant="neutral">
            {site.site_type}
          </Badge>
        </div>

        {site.description != null && (
          <Text size="sm" tone="soft" leading="relaxed" className="line-clamp-2">
            {site.description}
          </Text>
        )}

        {site.assets != null && site.assets.length > 0 && (
          <div className="flex flex-col gap-2">
            <Text variant="eyebrow" as="p">
              Assets
            </Text>
            <ul className="flex flex-col gap-1.5" aria-label="Asset inventory">
              {site.assets.map((asset, i) => {
                const { icon: Icon, color } =
                  ASSET_ICONS[asset.type.toLowerCase().replace(/\s+/g, '_')] ?? { icon: Cog, color: 'text-(--text-muted)' }
                return (
                  <li key={i} className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2">
                      <Icon className={cn('size-4 shrink-0', color)} aria-hidden="true" />
                      <Text as="span" size="sm" truncate className="capitalize">
                        {asset.type.replace(/_/g, ' ')}
                      </Text>
                      {asset.count > 1 && (
                        <Text as="span" mono size="xs" tone="muted">
                          ×{asset.count}
                        </Text>
                      )}
                    </div>
                    <Text as="span" mono size="sm" tone="soft" className="shrink-0 whitespace-nowrap">
                      {formatPower(asset.capacity_kw)}
                    </Text>
                  </li>
                )
              })}
            </ul>
          </div>
        )}

        {site.kpis != null && (
          <div className="mt-auto grid grid-cols-3 gap-3 border-t border-(--border-subtle) pt-4">
            <CardStat label="Self-use" value={site.kpis.self_consumption} unit="%" tone="brand" />
            <CardStat label="CO₂/yr" value={site.kpis.co2_reduction_tonnes_yr} unit="t" />
            <CardStat label="Flex" value={site.kpis.flexibility_mw} unit="MW" />
          </div>
        )}
      </CardContent>
    </Card>
  )
}
