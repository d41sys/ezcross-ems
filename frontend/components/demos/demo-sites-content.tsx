'use client'

import { useState } from 'react'
import { MapPinOff } from 'lucide-react'
import {
  Card,
  CardContent,
  CardHeader,
  CardStat,
  CardTitle,
  EmptyState,
  PageHeader,
  Separator,
  Text,
} from '@/components/ui'
import type { DemoSite } from '@/types/demo'
import { cn } from '@/lib/utils'
import { DEMO_COUNTRIES } from './demo-countries'
import { DemoCountryFilter } from './demo-country-filter'
import { DemoEuropeMap } from './demo-europe-map'
import { DemoSiteSpecs } from './demo-site-specs'

interface Props {
  sites: DemoSite[]
}

export function DemoSitesContent({ sites }: Props) {
  // Shared highlight: hovering a site card lights up its pin, and vice versa.
  const [activeId, setActiveId] = useState<number | null>(null)

  const withKpis = sites.filter((s) => s.kpis != null)
  const avgSelfUse = withKpis.length
    ? Math.round(withKpis.reduce((sum, s) => sum + (s.kpis?.self_consumption ?? 0), 0) / withKpis.length)
    : 0
  const totalCo2 = withKpis.reduce((sum, s) => sum + (s.kpis?.co2_reduction_tonnes_yr ?? 0), 0)
  const totalFlex = withKpis.reduce((sum, s) => sum + (s.kpis?.flexibility_mw ?? 0), 0)

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-10 px-4 py-8 sm:px-6 lg:px-8">
      <PageHeader
        eyebrow="EU pilot programme"
        title="Demo Sites"
        description="Real-world EU pilot sites demonstrating district energy flexibility across the Netherlands, Sweden and Belgium."
        stats={
          withKpis.length > 0
            ? [
                { label: 'Sites', value: sites.length },
                { label: 'Avg self-use', value: avgSelfUse, unit: '%', tone: 'brand' },
                { label: 'CO₂ avoided', value: totalCo2, unit: 't/yr' },
                { label: 'Flexibility', value: totalFlex, unit: 'MW' },
              ]
            : undefined
        }
      />

      <section aria-labelledby="demo-map-title" className="grid grid-cols-1 items-start gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            action={
              <Text size="sm" tone="soft" className="whitespace-nowrap">
                <Text as="span" mono>{sites.length}</Text> active site{sites.length !== 1 ? 's' : ''}
              </Text>
            }
          >
            <CardTitle id="demo-map-title">Site locations</CardTitle>
          </CardHeader>
          <CardContent>
            <DemoEuropeMap sites={sites} activeId={activeId} onActiveChange={setActiveId} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Coverage</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {sites.length === 0 ? (
              <EmptyState
                variant="dashed"
                size="compact"
                icon={<MapPinOff className="size-4" />}
                title="No demo sites available yet."
                description="Check back soon."
              />
            ) : (
              <ul className="flex flex-col gap-3">
                {DEMO_COUNTRIES.map((country) => {
                  const count = sites.filter((s) => s.country === country.code).length
                  return (
                    <li key={country.code} className="flex items-center justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <div aria-hidden="true" className={cn('size-2.5 shrink-0 rounded-full', country.fillClass)} />
                        <Text as="span" size="sm" weight="medium" truncate>
                          {country.label}
                        </Text>
                      </div>
                      <Text as="span" size="sm" tone="soft" className="whitespace-nowrap">
                        <Text as="span" mono>{count}</Text> site{count !== 1 ? 's' : ''}
                      </Text>
                    </li>
                  )
                })}
              </ul>
            )}
            {withKpis.length > 0 && (
              <>
                <Separator />
                <CardStat label="Sites with live KPIs" value={withKpis.length} unit={`of ${sites.length}`} />
              </>
            )}
          </CardContent>
        </Card>
      </section>

      <section aria-labelledby="demo-sites-title" className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <Text id="demo-sites-title" as="h2" variant="title" leading="snug">
            All sites
          </Text>
          <Text size="sm" tone="soft">
            Browse each EU pilot location. Hover a card to find it on the map.
          </Text>
        </div>
        <DemoCountryFilter sites={sites} onActiveChange={setActiveId} />
      </section>

      <Separator />

      <DemoSiteSpecs />
    </div>
  )
}
