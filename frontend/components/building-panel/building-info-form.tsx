'use client'

import { useState } from 'react'
import {
  Field,
  FieldLabel,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Switch,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import type { BuildingInfoState } from '@/types/environment-metadata'
import { FormSection, ParamRow } from './config-fields'

export interface BuildingInfoFormProps {
  buildingInfo: BuildingInfoState
  onChange: (info: BuildingInfoState) => void
  buildings?: readonly { id: number | string; name: string }[]
  /** Name and address; false where the caller already shows them above (the inspector header). */
  showIdentity?: boolean
}

const RETROFIT_PACKAGES: readonly BuildingInfoState['retrofitPackage'][] = ['Basecase', 'Basic', 'Advanced']

/** The four envelope values of `retrofitParameters`, in their stored order. */
const RETROFIT_FIELDS = [
  { label: 'External wall · REXT', unit: 'm²K/W', step: 0.01 },
  { label: 'Internal mass · RINT', unit: 'm²K/W', step: 0.01 },
  { label: 'Windows · UWIN', unit: 'W/m²K', step: 0.01 },
  { label: 'Infiltration · INFRATE', unit: '1/h', step: 0.01 },
] as const

/** "5.25,3.5,1.43,0.5" → one string per field (missing or non-numeric entries are empty). */
function splitRetrofitParameters(value: string): string[] {
  const parts = value.split(',').map((part) => part.trim())
  return RETROFIT_FIELDS.map((_, i) => (parts[i] && Number.isFinite(Number(parts[i])) ? parts[i] : ''))
}

// ── Address: one stored string, edited as "street & city" + postal code ─────

/** NL "1031 CC", SE "113 51", BE/DE-style four or five digits before the city. */
const POSTAL_CODE = /\b\d{4}\s?[A-Z]{2}\b|\b\d{3}\s\d{2}\b|(?<=^|[,\n]\s*)\d{4,5}(?=\s+\p{L}|\s*$)/u

export interface AddressParts {
  streetCity: string
  postalCode: string
}

/** "Buiksloterweg 12\n1031 CC Amsterdam" → { streetCity: "Buiksloterweg 12, Amsterdam", postalCode: "1031 CC" }. */
export function splitAddress(address: string): AddressParts {
  const match = POSTAL_CODE.exec(address)
  const rest = match ? address.slice(0, match.index) + address.slice(match.index + match[0].length) : address
  const streetCity = rest
    .split(/[\n,]/)
    .map((part) => part.trim())
    .filter(Boolean)
    .join(', ')
  return { streetCity, postalCode: match ? match[0] : '' }
}

/** Inverse of `splitAddress`: the postal code goes before the city (the last comma part). */
export function joinAddress({ streetCity, postalCode }: AddressParts): string {
  const postal = postalCode.trim()
  const street = streetCity.trim()
  if (!postal) return street
  const cut = street.lastIndexOf(',')
  if (cut === -1) return street ? `${street}, ${postal}` : postal
  return `${street.slice(0, cut).trim()}, ${postal} ${street.slice(cut + 1).trim()}`.trim()
}

/** Building identity and envelope settings as compact sections. */
export function BuildingInfoForm({ buildingInfo, onChange, buildings = [], showIdentity = true }: BuildingInfoFormProps) {
  function set<K extends keyof BuildingInfoState>(key: K, value: BuildingInfoState[K]) {
    onChange({ ...buildingInfo, [key]: value })
  }

  // Edit the two address parts locally (typing digits in the street must not jump into the postal code);
  // re-split only when the stored address changes to something these parts do not produce.
  const [address, setAddress] = useState(() => splitAddress(buildingInfo.address))
  const [seenAddress, setSeenAddress] = useState(buildingInfo.address)
  if (seenAddress !== buildingInfo.address) {
    setSeenAddress(buildingInfo.address)
    if (joinAddress(address) !== buildingInfo.address) setAddress(splitAddress(buildingInfo.address))
  }
  function setAddressPart(part: Partial<AddressParts>) {
    const next = { ...address, ...part }
    setAddress(next)
    set('address', joinAddress(next))
  }

  const retrofit = splitRetrofitParameters(buildingInfo.retrofitParameters)
  function setRetrofit(index: number, raw: string) {
    const next = [...retrofit]
    next[index] = raw.trim()
    set('retrofitParameters', next.join(','))
  }

  return (
    <div className="@container flex flex-col gap-4">
      {showIdentity ? (
      <FormSection title="Identity">
        <div className="grid grid-cols-1 gap-x-4 gap-y-3 @md:grid-cols-2">
          <div className={buildings.length === 0 ? '@md:col-span-2' : undefined}>
            <Input
              inputSize="sm"
              label="Building name"
              value={buildingInfo.name}
              onChange={(e) => set('name', e.target.value)}
              placeholder="e.g. Residential block A"
            />
          </div>
          {buildings.length > 0 ? (
            <Field>
              <FieldLabel htmlFor="building-group">Group</FieldLabel>
              <Select value={buildingInfo.groupBuildingId} onValueChange={(v) => set('groupBuildingId', v)}>
                <SelectTrigger id="building-group" aria-label="Building group" className="text-xs">
                  <SelectValue placeholder="Select a building" />
                </SelectTrigger>
                <SelectContent>
                  {buildings.map((b) => (
                    <SelectItem key={b.id} value={String(b.id)}>
                      {b.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          ) : null}
        </div>
        <div className="grid grid-cols-1 gap-x-4 gap-y-3 @md:grid-cols-[minmax(0,1fr)_9rem]">
          <Input
            inputSize="sm"
            label="Street & city"
            value={address.streetCity}
            onChange={(e) => setAddressPart({ streetCity: e.target.value })}
            placeholder="e.g. Buiksloterweg 12, Amsterdam"
          />
          <Input
            inputSize="sm"
            label="Postal code"
            value={address.postalCode}
            onChange={(e) => setAddressPart({ postalCode: e.target.value })}
            placeholder="1031 CC"
          />
        </div>
      </FormSection>
      ) : null}

      {/* Climate (weather station) is resolved by the backend from the location; not edited here. */}
      <FormSection title="Envelope parameters">
        <div className="flex flex-col gap-2">
          <div className="flex min-h-8 items-center justify-between gap-3">
            <FieldLabel htmlFor="building-thermal" className="text-xs font-normal text-(--text-soft)">
              Thermal demand (heating &amp; cooling)
            </FieldLabel>
            <Switch
              id="building-thermal"
              ariaLabel="Thermal demand"
              checked={buildingInfo.useThermalDemand}
              onCheckedChange={(checked) => set('useThermalDemand', checked)}
            />
          </div>
          <div className="flex flex-col gap-1.5 py-0.5">
            <Text size="xs" tone="soft">
              Retrofit package
            </Text>
            <ToggleGroup
              type="single"
              size="sm"
              equalWidth
              aria-label="Retrofit package"
              value={buildingInfo.retrofitPackage}
              onValueChange={(val) => {
                if (val) set('retrofitPackage', val as BuildingInfoState['retrofitPackage'])
              }}
              className="w-full"
            >
              {RETROFIT_PACKAGES.map((pkg) => (
                <ToggleGroupItem key={pkg} value={pkg}>
                  {pkg}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
          </div>
          <div className="flex flex-col gap-1 pt-0.5">
            {RETROFIT_FIELDS.map((field, i) => (
              <ParamRow
                key={field.label}
                label={field.label}
                unit={field.unit}
                step={field.step}
                min={0}
                value={retrofit[i]}
                onChange={(raw) => setRetrofit(i, raw)}
              />
            ))}
          </div>
        </div>
      </FormSection>
    </div>
  )
}
