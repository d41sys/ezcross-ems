import { useMemo, useState } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { LayoutGrid, List, Upload } from '@/components/ui/solar-icons'
import { Button } from './button'
import { Text } from './text'
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from './select'
import { ToggleGroup, ToggleGroupItem } from './toggle-group'
import {
  Toolbar,
  ToolbarActions,
  ToolbarActiveFilters,
  ToolbarFacetFilter,
  ToolbarFilters,
  ToolbarSearch,
  type ToolbarFacetOption,
} from './toolbar'

const meta: Meta<typeof Toolbar> = {
  title: 'Components/Toolbar',
  component: Toolbar,
  parameters: { layout: 'padded' },
}

export default meta
type Story = StoryObj<typeof Toolbar>

const DATASETS = [
  { name: 'Amsterdam-Noord LEC — 15 min load 2026', category: 'demand', country: 'NL' },
  { name: 'Uppsala Solby PV 450 kWp', category: 'pv', country: 'SE' },
  { name: 'KNMI De Bilt irradiance', category: 'weather', country: 'NL' },
  { name: 'EPEX day-ahead BE Q3', category: 'tariff', country: 'BE' },
  { name: 'Gent Dampoort heat pumps', category: 'demand', country: 'BE' },
]

const COUNTRY_OPTIONS: ToolbarFacetOption[] = [
  { value: 'NL', label: 'Netherlands', count: 2 },
  { value: 'BE', label: 'Belgium', count: 2 },
  { value: 'SE', label: 'Sweden', count: 1 },
]

const CATEGORY_LABEL: Record<string, string> = {
  all: 'All categories',
  demand: 'Demand',
  pv: 'PV',
  weather: 'Weather',
  tariff: 'Tariff',
}

function DatasetsToolbar({ initialCountries = [] as string[], initialSearch = '' }) {
  const [search, setSearch] = useState(initialSearch)
  const [category, setCategory] = useState('all')
  const [countries, setCountries] = useState<string[]>(initialCountries)
  const [view, setView] = useState('table')

  const visible = useMemo(
    () =>
      DATASETS.filter(
        (d) =>
          (category === 'all' || d.category === category) &&
          (countries.length === 0 || countries.includes(d.country)) &&
          d.name.toLowerCase().includes(search.trim().toLowerCase()),
      ),
    [search, category, countries],
  )

  const clearAll = () => {
    setSearch('')
    setCategory('all')
    setCountries([])
  }

  return (
    <div className="flex max-w-4xl flex-col gap-3">
      <Toolbar aria-label="Dataset filters">
        <ToolbarSearch aria-label="Search datasets" placeholder="Search datasets" value={search} onValueChange={setSearch} />
        <ToolbarFilters>
          <Select value={category} onValueChange={setCategory}>
            <SelectTrigger aria-label="Filter by category" className="h-9 w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {Object.entries(CATEGORY_LABEL).map(([value, label]) => (
                  <SelectItem key={value} value={value}>{label}</SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>
          <ToolbarFacetFilter title="Country" options={COUNTRY_OPTIONS} selected={countries} onSelectedChange={setCountries} />
        </ToolbarFilters>
        <ToolbarActions>
          <ToggleGroup type="single" size="sm" value={view} onValueChange={setView} aria-label="Records view">
            <ToggleGroupItem value="table" aria-label="Table view"><LayoutGrid /></ToggleGroupItem>
            <ToggleGroupItem value="list" aria-label="List view"><List /></ToggleGroupItem>
          </ToggleGroup>
          <Button size="sm" className="h-9">
            <Upload aria-hidden="true" />
            Upload
          </Button>
        </ToolbarActions>
      </Toolbar>
      <ToolbarActiveFilters
        filters={[
          ...(search.trim() ? [{ key: 'search', label: `“${search.trim()}”`, onRemove: () => setSearch('') }] : []),
          ...(category !== 'all' ? [{ key: 'category', label: CATEGORY_LABEL[category], onRemove: () => setCategory('all') }] : []),
          ...countries.map((c) => ({
            key: `country-${c}`,
            label: COUNTRY_OPTIONS.find((o) => o.value === c)?.label ?? c,
            onRemove: () => setCountries(countries.filter((x) => x !== c)),
          })),
        ]}
        onClearAll={clearAll}
      />
      <ul className="flex flex-col divide-y divide-(--border-subtle) rounded-lg border border-(--border-subtle) bg-(--surface-bg)">
        {visible.map((d) => (
          <li key={d.name} className="flex items-center justify-between px-3 py-2 text-sm text-(--text-default)">
            {d.name}
            <Text as="span" variant="eyebrow" className="text-eyebrow-sm">{d.country}</Text>
          </li>
        ))}
        {visible.length === 0 && (
          <li className="px-3 py-6 text-center text-sm text-(--text-muted)">
            <Text as="span" size="sm" tone="muted">No datasets match.</Text>
          </li>
        )}
      </ul>
    </div>
  )
}

export const Default: Story = {
  render: () => <DatasetsToolbar />,
}

/** Chips appear under the row only while a filter is active. */
export const WithActiveFilters: Story = {
  render: () => <DatasetsToolbar initialCountries={['NL', 'BE']} initialSearch="load" />,
}
