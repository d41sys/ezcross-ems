'use client'

import { useState } from 'react'
import { Construction } from 'lucide-react'
import { EmptyState, Text, ToggleGroup, ToggleGroupItem } from '@/components/ui'
import type { DemoSite } from '@/types/demo'
import { DEMO_COUNTRIES } from './demo-countries'
import { DemoSiteCard } from './demo-site-card'

interface Props {
  sites: DemoSite[]
  /** Forwarded to each card so hovering a card highlights its map pin. */
  onActiveChange?: (siteId: number | null) => void
}

export function DemoCountryFilter({ sites, onActiveChange }: Props) {
  const [active, setActive] = useState<string>('all')

  const visible = active === 'all' ? sites : sites.filter((s) => s.country === active)
  const options = [
    { value: 'all', label: 'All sites', count: sites.length },
    ...DEMO_COUNTRIES.map((c) => ({
      value: c.code,
      label: c.label,
      count: sites.filter((s) => s.country === c.code).length,
    })).filter((option) => option.count > 0),
  ]

  return (
    <div className="flex flex-col gap-4">
      <ToggleGroup
        type="single"
        value={active}
        onValueChange={(value) => {
          if (value) setActive(value)
        }}
        aria-label="Filter demos by country"
        className="self-start"
      >
        {options.map((option) => (
          <ToggleGroupItem key={option.value} value={option.value}>
            <Text as="span" className="whitespace-nowrap">{option.label}</Text>
            <Text as="span" mono size="xs" tone="muted">
              {option.count}
            </Text>
          </ToggleGroupItem>
        ))}
      </ToggleGroup>

      {visible.length > 0 ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {visible.map((site) => (
            <DemoSiteCard key={site.id} site={site} onActiveChange={onActiveChange} />
          ))}
        </div>
      ) : (
        <EmptyState
          variant="dashed"
          icon={<Construction className="size-6" />}
          title="No sites in this region yet"
          description="Check back soon as we expand coverage."
        />
      )}
    </div>
  )
}
