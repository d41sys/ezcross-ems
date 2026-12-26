'use client'

import { useEffect, useMemo, useState } from 'react'
import { Battery, Building2, Flame, Sun, Thermometer, Zap } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  Collapse,
  EmptyState,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  Text,
} from '@/components/ui'
import { getBuildingProfiles, type BuildingProfileSummary } from '@/lib/api/comparisons'
import { cn } from '@/lib/utils'
import {
  getBuildings,
  getAssets,
  updateBuilding,
  type Building,
  type Asset,
  type BuildingUpdate,
} from '@/lib/api/environments'

interface StepBuildingProps {
  environmentId: number
  value: number[]
  token: string
  onChange: (ids: number[]) => void
  /** Only MetaLearn enforces the dataset profile count as a hard cap. */
  enforceDatasetCapacity: boolean
  datasetBuildingCount: number | null
  datasetName: string | null
  /** Canned dataset profiles (Building_1..N) for explicit mapping; null hides the dropdown. */
  datasetProfiles: string[] | null
  /** Real building name -> canned profile chosen per building. */
  profileMap: Record<string, string>
  onAssignProfile: (buildingName: string, profile: string | null) => void
}

interface BuildingConfigurationSectionProps {
  building: Building
  token: string
  expanded: boolean
  onToggle: () => void
  onSaved: (building: Building) => void
  /** Canned dataset profiles available for explicit mapping (Building_1..N). */
  datasetProfiles: string[] | null
  assignedProfile: string | null
  onAssignProfile: (profile: string | null) => void
}

/** Explicit real-building -> canned dataset-profile mapping (Building_1..N),
 *  mirroring the Step 2 dataset picker pattern. */
function DatasetProfileSelect({
  datasetProfiles,
  assignedProfile,
  onAssignProfile,
}: {
  datasetProfiles: string[] | null
  assignedProfile: string | null
  onAssignProfile: (profile: string | null) => void
}) {
  if (datasetProfiles === null) return null
  return (
    <div className="min-w-0 flex-1">
      <Text size="sm" tone="soft" className="mb-1 block">
        Dataset profile
      </Text>
      {datasetProfiles.length === 0 ? (
        <Text size="sm" tone="soft">
          Selected dataset has no building profiles.
        </Text>
      ) : (
        <Select
          value={assignedProfile ?? '__auto__'}
          onValueChange={(profile) => onAssignProfile(profile === '__auto__' ? null : profile)}
        >
          <SelectTrigger className="w-full text-sm">
            <SelectValue placeholder="Auto (selection order)" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__auto__">Auto (selection order)</SelectItem>
            {datasetProfiles.map((profile) => (
              <SelectItem key={profile} value={profile}>
                {profile}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
    </div>
  )
}

/** Demand profile picker — lists existing profiles; uploads live in the
 *  environment editor, not inside the wizard. */
function DemandProfileSelect({ token, buildingId }: { token: string; buildingId: number }) {
  const [profiles, setProfiles] = useState<BuildingProfileSummary[] | null>(null)
  const [error, setError] = useState(false)
  const requestKey = `${token}:${buildingId}`
  const [prevRequestKey, setPrevRequestKey] = useState(requestKey)
  if (prevRequestKey !== requestKey) {
    setPrevRequestKey(requestKey)
    setProfiles(null)
    setError(false)
  }

  useEffect(() => {
    let active = true
    getBuildingProfiles(token, buildingId)
      .then((rows) => {
        if (active) setProfiles(rows.filter((p) => p.kind === 'demand'))
      })
      .catch(() => {
        if (active) setError(true)
      })
    return () => {
      active = false
    }
  }, [token, buildingId])

  return (
    <div className="min-w-0 flex-1">
      <Text size="sm" tone="soft" className="mb-1 block">
        Demand profile
      </Text>
      {error ? (
        <Text size="sm" tone="danger">
          Failed to load profiles.
        </Text>
      ) : profiles === null ? (
        <Skeleton className="h-9 w-full rounded-token-md" />
      ) : profiles.length === 0 ? (
        <Text size="sm" tone="soft">
          None uploaded — add one in the environment editor.
        </Text>
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          {profiles.map((profile) => (
            <Badge key={profile.year} variant="info" size="sm" mono>
              {profile.year} · {profile.row_count}h
            </Badge>
          ))}
        </div>
      )}
    </div>
  )
}

function BuildingConfigurationSection({
  building,
  token,
  expanded,
  onToggle,
  onSaved,
  datasetProfiles,
  assignedProfile,
  onAssignProfile,
}: BuildingConfigurationSectionProps) {
  const [draft, setDraft] = useState(() => ({
    building_type: building.building_type,
    floor_area_m2: String(building.floor_area_m2),
    num_floors: String(building.num_floors),
    construction_year: building.construction_year == null ? '' : String(building.construction_year),
    height_m: building.height_m == null ? '' : String(building.height_m),
    heating_demand_kwh_m2_yr: building.heating_demand_kwh_m2_yr == null ? '' : String(building.heating_demand_kwh_m2_yr),
    cooling_demand_kwh_m2_yr: building.cooling_demand_kwh_m2_yr == null ? '' : String(building.cooling_demand_kwh_m2_yr),
    electricity_demand_kwh_m2_yr: building.electricity_demand_kwh_m2_yr == null ? '' : String(building.electricity_demand_kwh_m2_yr),
  }))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  function numberOrNull(value: string): number | null {
    const parsed = Number(value)
    return value.trim() === '' || !Number.isFinite(parsed) ? null : parsed
  }

  async function save() {
    const floorArea = Number(draft.floor_area_m2)
    const floors = Number(draft.num_floors)
    if (!draft.building_type.trim() || !Number.isFinite(floorArea) || floorArea <= 0 || !Number.isInteger(floors) || floors < 1) {
      setError('Enter a building type, positive floor area, and at least one floor.')
      return
    }
    const payload: BuildingUpdate = {
      building_type: draft.building_type.trim(),
      floor_area_m2: floorArea,
      num_floors: floors,
      construction_year: numberOrNull(draft.construction_year),
      height_m: numberOrNull(draft.height_m),
      heating_demand_kwh_m2_yr: numberOrNull(draft.heating_demand_kwh_m2_yr),
      cooling_demand_kwh_m2_yr: numberOrNull(draft.cooling_demand_kwh_m2_yr),
      electricity_demand_kwh_m2_yr: numberOrNull(draft.electricity_demand_kwh_m2_yr),
    }
    setSaving(true)
    setError(null)
    try {
      onSaved(await updateBuilding(token, building.id, payload))
    } catch {
      setError('Failed to save building configuration.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card className="p-3">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <Text size="sm" weight="semibold" className="truncate text-(--text-default)">
            {building.name}
          </Text>
          <Text size="sm" tone="soft" className="truncate mt-0.5">
            {[building.building_type, `${building.floor_area_m2} m²`, `${building.num_floors} floor${building.num_floors !== 1 ? 's' : ''}`].join(' · ')}
          </Text>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="shrink-0"
          aria-expanded={expanded}
          onClick={onToggle}
        >
          {expanded ? 'Close' : 'Edit'}
        </Button>
      </div>
      <Collapse open={expanded} lazy innerClassName="-m-1 p-1">
        <div className="mt-3 border-t border-(--border-subtle) pt-3">
          <div className="grid grid-cols-2 gap-2">
            <Input label="Type" value={draft.building_type} onChange={e => setDraft(prev => ({ ...prev, building_type: e.target.value }))} />
            <Input label="Floor area (m²)" type="number" min={1} value={draft.floor_area_m2} onChange={e => setDraft(prev => ({ ...prev, floor_area_m2: e.target.value }))} />
            <Input label="Floors" type="number" min={1} step={1} value={draft.num_floors} onChange={e => setDraft(prev => ({ ...prev, num_floors: e.target.value }))} />
            <Input label="Height (m)" type="number" min={0} value={draft.height_m} onChange={e => setDraft(prev => ({ ...prev, height_m: e.target.value }))} />
            <Input label="Built" type="number" min={1800} value={draft.construction_year} onChange={e => setDraft(prev => ({ ...prev, construction_year: e.target.value }))} />
            <Input label="Electricity (kWh/m²·yr)" type="number" min={0} value={draft.electricity_demand_kwh_m2_yr} onChange={e => setDraft(prev => ({ ...prev, electricity_demand_kwh_m2_yr: e.target.value }))} />
            <Input label="Heating (kWh/m²·yr)" type="number" min={0} value={draft.heating_demand_kwh_m2_yr} onChange={e => setDraft(prev => ({ ...prev, heating_demand_kwh_m2_yr: e.target.value }))} />
            <Input label="Cooling (kWh/m²·yr)" type="number" min={0} value={draft.cooling_demand_kwh_m2_yr} onChange={e => setDraft(prev => ({ ...prev, cooling_demand_kwh_m2_yr: e.target.value }))} />
          </div>
          {error && <Text size="sm" tone="danger" className="mt-2">{error}</Text>}
          {datasetProfiles !== null && (
            <div className="mt-3 flex items-end justify-between gap-3">
              <DatasetProfileSelect
                datasetProfiles={datasetProfiles}
                assignedProfile={assignedProfile}
                onAssignProfile={onAssignProfile}
              />
            </div>
          )}
          <div className="mt-3 flex items-end justify-between gap-3">
            <DemandProfileSelect token={token} buildingId={building.id} />
            <Button type="button" size="sm" onClick={() => void save()} disabled={saving}>
              {saving ? 'Saving…' : 'Save changes'}
            </Button>
          </div>
        </div>
      </Collapse>
    </Card>
  )
}

export function StepBuilding({
  environmentId,
  value,
  token,
  onChange,
  enforceDatasetCapacity,
  datasetBuildingCount,
  datasetName,
  datasetProfiles,
  profileMap,
  onAssignProfile,
}: StepBuildingProps) {
  const [buildings, setBuildings] = useState<Building[]>([])
  const [assets, setAssets] = useState<Asset[]>([])
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [assetsFailed, setAssetsFailed] = useState(false)
  const [expandedId, setExpandedId] = useState<number | null>(null)

  useEffect(() => {
    Promise.all([
      getBuildings(token, environmentId),
      getAssets(token, environmentId).catch(() => null),
    ])
      .then(([blds, asts]) => {
        setBuildings(blds)
        setAssets(asts ?? [])
        setAssetsFailed(asts === null)
        setFailed(false)
      })
      .catch(() => {
        setBuildings([])
        setFailed(true)
      })
      .finally(() => setLoading(false))
  }, [environmentId, token])

  const assetsByBuilding = useMemo(() => {
    const map: Record<number, Asset[]> = {}
    for (const a of assets) {
      if (a.building_id != null) {
        if (!map[a.building_id]) map[a.building_id] = []
        map[a.building_id].push(a)
      }
    }
    return map
  }, [assets])

  function toggle(id: number) {
    if (value.includes(id)) {
      onChange(value.filter((v) => v !== id))
      return
    }
    if (enforceDatasetCapacity && datasetBuildingCount !== null && value.length >= datasetBuildingCount) return
    onChange([...value, id])
  }

  const capacityReached =
    enforceDatasetCapacity &&
    datasetBuildingCount !== null &&
    value.length >= datasetBuildingCount

  const profileIndexById = useMemo(() => {
    const map: Record<number, number> = {}
    value.forEach((id, i) => {
      map[id] = i + 1
    })
    return map
  }, [value])

  const selectedBuildings = useMemo(
    () =>
      value
        .map((id) => buildings.find((building) => building.id === id))
        .filter((building): building is Building => building !== undefined),
    [buildings, value],
  )

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <div className="px-1">
          <Text weight="semibold" className="text-(--text-default)">
            Target buildings
          </Text>
          {datasetBuildingCount !== null && datasetName ? (
            <Text size="sm" tone="soft" className="mt-0.5">
              {datasetName} provides {datasetBuildingCount} building profile{datasetBuildingCount !== 1 ? 's' : ''} — up to {datasetBuildingCount} can be selected. Each selected building maps, in selection order, onto the dataset&apos;s canned profiles.
            </Text>
          ) : (
            <Text size="sm" tone="soft" className="mt-0.5">
              Select buildings to include in this optimisation run. Building assets and data profiles are loaded from the environment metadata.
            </Text>
          )}
          {capacityReached && datasetBuildingCount !== null && buildings.length > datasetBuildingCount && (
            <Text size="sm" tone="danger" className="mt-1">
              Capacity reached: {datasetName} has {datasetBuildingCount} profile{datasetBuildingCount !== 1 ? 's' : ''}, and this environment has {buildings.length} buildings. Deselect one to select another.
            </Text>
          )}
        </div>

        {loading ? (
          <div className="flex flex-col gap-2">
            <Skeleton className="h-14 w-full rounded-token-md" />
            <Skeleton className="h-14 w-full rounded-token-md" />
            <Skeleton className="h-14 w-full rounded-token-md" />
          </div>
        ) : buildings.length === 0 ? (
          <EmptyState
            size="compact"
            icon={<Building2 />}
            title={
              failed
                ? 'The buildings of this environment could not be loaded. Go back a step and try again.'
                : 'No buildings found in this environment. Add buildings in the environment editor first.'
            }
          />
        ) : (
          <div className="flex flex-col gap-2">
            {assetsFailed && (
              <Alert variant="danger" description="The assets of these buildings could not be loaded, so PV, batteries and heat pumps are not shown." />
            )}
            {buildings.map((b) => {
              const isSelected = value.includes(b.id)
              const bAssets = assetsByBuilding[b.id] ?? []
              const pvAsset = bAssets.find((a) =>
                a.asset_type.toLowerCase().includes('pv') || a.asset_type.toLowerCase().includes('solar'),
              )
              const batAsset = bAssets.find((a) =>
                a.asset_type.toLowerCase().includes('battery') || a.asset_type.toLowerCase().includes('storage'),
              )
              const hpAsset = bAssets.find((a) =>
                a.asset_type.toLowerCase().includes('heat') || a.asset_type.toLowerCase().includes('pump'),
              )
              const disabled = !isSelected && capacityReached
              const profileIndex = profileIndexById[b.id]

              return (
                <Card
                  key={b.id}
                  selectable
                  selectionMode="multiple"
                  selected={isSelected}
                  onClick={() => !disabled && toggle(b.id)}
                  className={cn('p-4', disabled && 'opacity-50 pointer-events-none')}
                >
                  <div className="flex items-start gap-3">
                    <Building2 className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                      <Text weight="medium" size="sm" className="text-(--text-default)">
                        {b.name}
                      </Text>
                      <Text size="sm" tone="soft" className="mt-0.5">
                        {[
                          b.building_type,
                          `${b.floor_area_m2} m²`,
                          `${b.num_floors} floor${b.num_floors !== 1 ? 's' : ''}`,
                          b.construction_year != null ? `built ${b.construction_year}` : null,
                        ].filter(Boolean).join(' · ')}
                      </Text>
                      <div className="mt-2 space-y-1.5">
                        {(b.electricity_demand_kwh_m2_yr != null ||
                          b.heating_demand_kwh_m2_yr != null ||
                          b.cooling_demand_kwh_m2_yr != null) && (
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
                            {b.electricity_demand_kwh_m2_yr != null && (
                              <div className="inline-flex items-center gap-1">
                                <Zap className="size-3 text-(--text-muted)" aria-hidden="true" />
                                <Text size="sm" tone="soft" mono>
                                  {b.electricity_demand_kwh_m2_yr} kWh/m²·yr electricity
                                </Text>
                              </div>
                            )}
                            {b.heating_demand_kwh_m2_yr != null && (
                              <div className="inline-flex items-center gap-1">
                                <Flame className="size-3 text-(--text-muted)" aria-hidden="true" />
                                <Text size="sm" tone="soft" mono>
                                  {b.heating_demand_kwh_m2_yr} kWh/m²·yr heating
                                </Text>
                              </div>
                            )}
                            {b.cooling_demand_kwh_m2_yr != null && (
                              <div className="inline-flex items-center gap-1">
                                <Thermometer className="size-3 text-(--text-muted)" aria-hidden="true" />
                                <Text size="sm" tone="soft" mono>
                                  {b.cooling_demand_kwh_m2_yr} kWh/m²·yr cooling
                                </Text>
                              </div>
                            )}
                          </div>
                        )}
                        <div className="flex flex-wrap items-center gap-1.5">
                          {b.is_energy_hub && (
                            <Badge variant="info" size="xs">
                              Energy hub
                            </Badge>
                          )}
                          {b.connected_to_network && (
                            <Badge variant="neutral" size="xs">
                              Grid connected
                            </Badge>
                          )}
                          {pvAsset && (
                            <Badge variant="warning" size="xs" mono icon={<Sun className="size-3" />}>
                              PV {pvAsset.capacity_kw} kW
                            </Badge>
                          )}
                          {batAsset && (
                            <Badge variant="info" size="xs" mono icon={<Battery className="size-3" />}>
                              BESS {batAsset.capacity_kw} kW{batAsset.storage_kwh ? ` / ${batAsset.storage_kwh} kWh` : ''}
                            </Badge>
                          )}
                          {hpAsset && (
                            <Badge variant="neutral" size="xs" mono icon={<Flame className="size-3" />}>
                              HP {hpAsset.capacity_kw} kW
                            </Badge>
                          )}
                          {profileIndex !== undefined && datasetBuildingCount !== null && (
                            <Badge variant="success" size="xs" mono>
                              → profile #{profileIndex}
                            </Badge>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                </Card>
              )
            })}
          </div>
        )}
      </div>

      {selectedBuildings.length > 0 && (
        <div className="flex flex-col gap-2">
          {selectedBuildings.map((building) => (
            <BuildingConfigurationSection
              key={building.id}
              building={building}
              token={token}
              expanded={expandedId === building.id}
              onToggle={() =>
                setExpandedId((current) => (current === building.id ? null : building.id))
              }
              onSaved={(updated) =>
                setBuildings((current) =>
                  current.map((item) => (item.id === updated.id ? updated : item)),
                )
              }
              datasetProfiles={datasetProfiles}
              assignedProfile={profileMap[building.name] ?? null}
              onAssignProfile={(profile) => onAssignProfile(building.name, profile)}
            />
          ))}
        </div>
      )}
    </div>
  )
}
