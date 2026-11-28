'use client'

import { useEffect, useId, useState } from 'react'
import { Battery, Car, ChevronDown, Cog, FileQuestion, Sun, Thermometer } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import {
  Alert,
  AlertDescription,
  Badge,
  Button,
  Card,
  CardContent,
  Collapse,
  CardHeader,
  CardStat,
  CardTitle,
  EmptyState,
  SkeletonCard,
  Text,
  type BadgeVariant,
} from '@/components/ui'
import { formatNumber, formatPower } from '@/lib/formatters'
import { cn } from '@/lib/utils'

// ── Types ──────────────────────────────────────────────────────────────────────

interface SiteConfigAsset {
  type: string
  capacity_kw: number
  count?: number
}

interface SiteConfigBuilding {
  name?: string
  type?: string
  floor_area_m2?: number
  count?: number
}

interface SiteConfig {
  id?: number | string
  name: string
  description?: string | null
  project_type?: string
  latitude?: number
  longitude?: number
  buildings?: SiteConfigBuilding[]
  assets: SiteConfigAsset[]
}

// ── Asset icon map ─────────────────────────────────────────────────────────────

const ASSET_ICON_MAP: Record<string, React.ReactNode> = {
  SOLAR_PV:   <Sun         className="size-4 shrink-0 text-(--node-pv)"          aria-hidden="true" />,
  BATTERY:    <Battery     className="size-4 shrink-0 text-(--node-bess)"        aria-hidden="true" />,
  EV_CHARGER: <Car         className="size-4 shrink-0 text-(--node-elec-demand)" aria-hidden="true" />,
  HEAT_PUMP:  <Thermometer className="size-4 shrink-0 text-(--node-heat-pump)"   aria-hidden="true" />,
}

const PROJECT_TYPE_BADGE: Record<string, BadgeVariant> = {
  DISTRICT:        'info',
  SINGLE_BUILDING: 'success',
  ENERGY_HUB:      'brand',
}

// ── Inventory row ─────────────────────────────────────────────────────────────

function InventoryRow({ icon, label, count, value }: { icon?: React.ReactNode; label: string; count?: number; value?: string }) {
  return (
    <li className="flex items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-2">
        {icon}
        <Text as="span" size="sm" truncate className="capitalize">
          {label}
        </Text>
        {count != null && count > 1 && (
          <Text as="span" mono size="xs" tone="muted">
            ×{count}
          </Text>
        )}
      </div>
      {value && (
        <Text as="span" mono size="sm" tone="soft" className="shrink-0 whitespace-nowrap">
          {value}
        </Text>
      )}
    </li>
  )
}

// ── Site spec card (collapsible) ───────────────────────────────────────────────

function SiteSpecCard({ config }: { config: SiteConfig }) {
  const [open, setOpen] = useState(true)

  const totalCapacity = config.assets.reduce((sum, a) => sum + a.capacity_kw, 0)
  const totalArea = config.buildings?.reduce((sum, b) => sum + (b.floor_area_m2 ?? 0), 0) ?? 0
  const bodyId = useId()

  return (
    <Card className="flex flex-col">
      <CardHeader
        action={
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={bodyId}
            aria-label={open ? `Hide ${config.name} details` : `Show ${config.name} details`}
          >
            <ChevronDown
              className={cn('size-4 transition-transform duration-150 motion-reduce:transition-none', open && 'rotate-180')}
              aria-hidden="true"
            />
          </Button>
        }
      >
        <CardTitle>{config.name}</CardTitle>
        {config.project_type && (
          <div className="flex">
            <Badge size="sm" mono variant={PROJECT_TYPE_BADGE[config.project_type] ?? 'neutral'}>
              {config.project_type.replace(/_/g, ' ')}
            </Badge>
          </div>
        )}
      </CardHeader>

      <Collapse open={open} id={bodyId}>
        <CardContent className="flex flex-col gap-4">
          {(totalCapacity > 0 || totalArea > 0) && (
            <div className="grid grid-cols-2 gap-3">
              {totalCapacity > 0 && <CardStat label="Capacity" value={formatPower(totalCapacity)} />}
              {totalArea > 0 && <CardStat label="Floor area" value={formatNumber(totalArea)} unit="m²" />}
            </div>
          )}

          {config.description && (
            <Text size="sm" tone="soft" leading="relaxed">
              {config.description}
            </Text>
          )}

          {config.latitude !== undefined && config.longitude !== undefined && (
            <div className="flex items-center justify-between gap-3">
              <Text variant="eyebrow">Coordinates</Text>
              <Text as="span" mono size="xs" tone="soft" className="whitespace-nowrap">
                {formatNumber(config.latitude, 5)}, {formatNumber(config.longitude, 5)}
              </Text>
            </div>
          )}

          {config.buildings && config.buildings.length > 0 && (
            <div className="flex flex-col gap-2 border-t border-(--border-subtle) pt-4">
              <Text variant="eyebrow" as="p">Buildings</Text>
              <ul className="flex flex-col gap-1.5" aria-label="Building inventory">
                {config.buildings.map((bld, i) => (
                  <InventoryRow
                    key={i}
                    label={bld.name ?? (bld.type ? bld.type.replace(/_/g, ' ').toLowerCase() : 'Building')}
                    count={bld.count}
                    value={bld.floor_area_m2 ? `${formatNumber(bld.floor_area_m2)} m²` : undefined}
                  />
                ))}
              </ul>
            </div>
          )}

          {config.assets.length > 0 && (
            <div className="flex flex-col gap-2 border-t border-(--border-subtle) pt-4">
              <Text variant="eyebrow" as="p">Assets</Text>
              <ul className="flex flex-col gap-1.5" aria-label="Asset list">
                {config.assets.map((asset, i) => (
                  <InventoryRow
                    key={i}
                    icon={
                      ASSET_ICON_MAP[asset.type.toUpperCase().replace(/[\s-]/g, '_')] ??
                      <Cog className="size-4 shrink-0 text-(--text-soft)" aria-hidden="true" />
                    }
                    label={asset.type.replace(/_/g, ' ').toLowerCase()}
                    count={asset.count}
                    value={formatPower(asset.capacity_kw)}
                  />
                ))}
              </ul>
            </div>
          )}
        </CardContent>
      </Collapse>
    </Card>
  )
}

// ── Main exported component ────────────────────────────────────────────────────

export function DemoSiteSpecs() {
  const [configs, setConfigs] = useState<SiteConfig[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    apiFetch<SiteConfig[]>('/demos/configs')
      .then((data) => setConfigs(data))
      .catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : 'Failed to load site specifications'
        setError(msg)
        setConfigs([])
      })
  }, [])

  return (
    <section aria-labelledby="site-specs-heading" className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text id="site-specs-heading" as="h2" variant="title" leading="snug">
          Site specs
        </Text>
        <Text size="sm" tone="soft">
          Real configuration data for each pilot site
        </Text>
      </div>

      {error && (
        <Alert variant="danger">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {configs === null && !error && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3" aria-busy="true" aria-label="Loading site specs">
          {[0, 1, 2].map((i) => (
            <SkeletonCard key={i} media={false} />
          ))}
        </div>
      )}

      {configs !== null && configs.length === 0 && !error && (
        <EmptyState
          variant="dashed"
          icon={<FileQuestion className="size-5" />}
          title="No site specifications available."
        />
      )}

      {configs !== null && configs.length > 0 && (
        <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-3">
          {configs.map((cfg, i) => (
            <SiteSpecCard key={cfg.id ?? i} config={cfg} />
          ))}
        </div>
      )}
    </section>
  )
}
