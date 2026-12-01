'use client'

import { useEffect, useMemo, useRef, useState, type TouchEvent, type WheelEvent } from 'react'
import {
  BatteryCharging,
  Building2,
  Flame,
  Plus,
  SolarPanel,
  ThermometerSun,
  Trash2,
  X,
  Zap,
} from 'lucide-react'
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
  Badge,
  Button,
  Card,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  IconTile,
  Input,
  Separator,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { formatNumber } from '@/lib/formatters'
import { BUILDING_TYPES } from '@/lib/constants'
import {
  createAsset,
  deleteAsset,
  getAssetParameters,
  getBuildingAssets,
  getBuildingParameters,
  setBuildingParameters,
  setAssetParameters,
  type Asset,
  type Building,
  updateBuilding,
  type EnvironmentRun,
} from '@/lib/api/environments'
import { downloadDataset, getDatasets, type Dataset } from '@/lib/api/datasets'
import { listForecastTasks, type ForecastTask } from '@/lib/api/forecast-tasks'
import {
  getBuildingProfiles,
  uploadDemandProfile,
  uploadPvProfile,
  type BuildingProfileKind,
  type BuildingProfileSummary,
} from '@/lib/api/comparisons'
import { ASSET_FIELDS, type FieldDef } from '@/components/asset-forms/field-schemas'
import type { BuildingInfoState } from '@/types/environment-metadata'
import { BuildingInfoForm } from './building-info-form'
import { BuildingPreview } from './building-preview'
import { BuildingRunResults } from './building-run-results'
import { AssetSourceField, ASSET_SOURCE_SLOTS, type SourceRef } from './asset-sources'
import { ForecastProfileSource } from './forecast-profile-source'
import { FormSection, ParamRow, ProfileSourceField, type AppliedProfile } from './config-fields'
import { SITE_ASSET_META, heatPumpCop, siteAssetFigures, siteAssetFromApi } from './site-assets'
import { useFocusTrap } from '@/hooks/use-focus-trap'

// ── Types ─────────────────────────────────────────────────────────────────────

const DEFAULT_BUILDING_INFO: BuildingInfoState = {
  name: '',
  groupBuildingId: '',
  address: '',
  useThermalDemand: true,
  parameterFileName: '',
  weatherAddress: '',
  retrofitPackage: 'Basecase',
  retrofitParameters: '',
}

export interface BuildingDetailDialogProps {
  building: Building
  token: string
  onClose: () => void
  onAssetsUpdated?: (buildingId: number, assets: Asset[]) => void
  buildingInfo?: BuildingInfoState
  onBuildingInfoChange?: (info: BuildingInfoState) => void
  onBuildingUpdated?: (building: Building) => void
  /**
   * Render inline in the caller's panel instead of as a modal dialog: no backdrop, no focus trap,
   * so the rest of the page stays usable. Callers key it by building id.
   */
  embedded?: boolean
  /** Runs of this building, newest first (embedded only). */
  runs?: readonly EnvironmentRun[]
  /** Open one run's results (embedded only). */
  onOpenRun?: (run: EnvironmentRun) => void
  /** Reports whether asset parameters are edited but not saved. Reports false when it unmounts. */
  onDirtyChange?: (dirty: boolean) => void
}

type AssetKind = 'pvNode' | 'bessNode' | 'heatPumpNode' | 'boilerNode' | 'evChargerNode'

type Section = 'building' | 'assets' | `asset-${number}`

/** One profile kind's upload from this dialog. */
interface ProfileSlot {
  applied: AppliedProfile | null
  applying: boolean
  error: string | null
}

const IDLE_PROFILE: ProfileSlot = { applied: null, applying: false, error: null }

interface AssetDefinition {
  kind: AssetKind
  assetType: string
  label: string
  icon: typeof SolarPanel
  defaultCapacityKw: number
  defaultStorageKwh?: number | null
  defaultEfficiency?: number | null
}

// ── Catalogue ─────────────────────────────────────────────────────────────────

const ASSET_DEFINITIONS: AssetDefinition[] = [
  { kind: 'pvNode', assetType: 'SOLAR_PV', label: 'Solar PV', icon: SolarPanel, defaultCapacityKw: 10 },
  {
    kind: 'bessNode',
    assetType: 'BATTERY',
    label: 'Battery',
    icon: BatteryCharging,
    defaultCapacityKw: 20,
    defaultStorageKwh: 40,
    defaultEfficiency: 0.95,
  },
  {
    kind: 'heatPumpNode',
    assetType: 'HEAT_PUMP',
    label: 'Heat pump',
    icon: ThermometerSun,
    defaultCapacityKw: 12,
    defaultEfficiency: 0.35,
  },
  { kind: 'boilerNode', assetType: 'BOILER', label: 'Boiler', icon: Flame, defaultCapacityKw: 20, defaultEfficiency: 0.9 },
  { kind: 'evChargerNode', assetType: 'EV_CHARGER', label: 'EV charger', icon: Zap, defaultCapacityKw: 11 },
]

const DEF_BY_TYPE: Record<string, AssetDefinition> = Object.fromEntries(
  ASSET_DEFINITIONS.map((d) => [d.assetType, d])
)

/** PV sizing next to its generation profile (the shared schema has no PV fields). */
const PV_FIELDS: FieldDef[] = [
  { key: 'capacity_kw', label: 'Peak capacity', unit: 'kWp', min: 0, max: 100000, step: 1 },
  { key: 'pv_factor', label: 'PV factor', unit: '×', min: 0, max: 5, step: 0.01, hint: 'Scales the generation profile' },
]

const BUILDING_TYPE_LABEL: Record<string, string> = Object.fromEntries(
  BUILDING_TYPES.map((t) => [t.value, t.label])
)

function paramKey(field: FieldDef) {
  return `assets.${field.key}`
}

function defaultParamValue(asset: Asset, field: FieldDef): number {
  if (field.key === 'capacity_kw') return asset.capacity_kw
  if (field.key === 'storage_kwh') return asset.storage_kwh ?? 0
  if (field.key === 'pv_factor') return 1
  if (field.key === 'efficiency') {
    const eff = asset.efficiency ?? 0
    if (asset.asset_type === 'HEAT_PUMP') return heatPumpCop(eff)
    return field.max > 10 ? eff * 100 : eff
  }
  return field.min
}

// ── Component ─────────────────────────────────────────────────────────────────

export function BuildingDetailDialog({
  building,
  token,
  onClose,
  onAssetsUpdated,
  buildingInfo = DEFAULT_BUILDING_INFO,
  onBuildingInfoChange,
  embedded = false,
  runs = [],
  onOpenRun,
  onBuildingUpdated,
  onDirtyChange,
}: BuildingDetailDialogProps) {
  // Controlled by the environment page; falls back to local state so the fields always respond.
  const [localInfo, setLocalInfo] = useState(buildingInfo)
  const info = onBuildingInfoChange ? buildingInfo : localInfo
  const setInfo = onBuildingInfoChange ?? setLocalInfo
  const [assets, setAssets] = useState<Asset[]>([])
  const [paramDrafts, setParamDrafts] = useState<Record<number, Record<string, unknown>>>({})
  const [dirtyIds, setDirtyIds] = useState<ReadonlySet<number>>(new Set())
  const [section, setSection] = useState<Section>('building')
  /** Expanded asset in the editor accordion ('' = all collapsed). */
  const [openAssetId, setOpenAssetId] = useState('')
  const [addMenuOpen, setAddMenuOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  /** The building's name as stored, and the name being typed (saved with the footer's Save). */
  const [nameBase, setNameBase] = useState(building.name)
  const [nameDraft, setNameDraft] = useState(building.name)
  const [addressBase, setAddressBase] = useState('')
  const [addressDraft, setAddressDraft] = useState('')
  const [addressReady, setAddressReady] = useState(false)
  const [creatingType, setCreatingType] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [initialLoading, setInitialLoading] = useState(true)
  const [datasets, setDatasets] = useState<Dataset[] | null>(null)
  const [forecastTasks, setForecastTasks] = useState<ForecastTask[] | null>(null)
  /** Stored profile summaries; scoped experiments read the selected run year. */
  const [storedProfiles, setStoredProfiles] = useState<BuildingProfileSummary[] | null>(null)
  const [profileSlots, setProfileSlots] = useState<Record<BuildingProfileKind, ProfileSlot>>({ demand: IDLE_PROFILE, pv: IDLE_PROFILE })

  // The site pane comes first in the DOM; start focus on Close so no asset chip is focused (and highlighted) on open.
  const closeRef = useRef<HTMLButtonElement>(null)
  const focusTrapOptions = useMemo(() => ({ initialFocus: closeRef }), [])
  const focusTrapRef = useFocusTrap(!embedded, focusTrapOptions)

  const onAssetsUpdatedRef = useRef(onAssetsUpdated)
  useEffect(() => {
    onAssetsUpdatedRef.current = onAssetsUpdated
  })

  const nameInvalid = nameDraft.trim() === ''
  const nameChanged = nameDraft.trim() !== nameBase
  const addressChanged = addressDraft.trim() !== addressBase
  const dirty = dirtyIds.size > 0 || nameChanged || addressChanged
  // The stored name moved on (another save, an edit elsewhere): the field follows it.
  useEffect(() => {
    setNameBase(building.name)
    setNameDraft(building.name)
  }, [building.id, building.name])
  const onDirtyChangeRef = useRef(onDirtyChange)
  useEffect(() => {
    onDirtyChangeRef.current = onDirtyChange
  })
  useEffect(() => {
    onDirtyChangeRef.current?.(dirty)
  }, [dirty])
  useEffect(() => () => onDirtyChangeRef.current?.(false), [])

  // Identity belongs to this building, not to the environment-wide weather/configuration form.
  useEffect(() => {
    let live = true
    setAddressReady(false)
    getBuildingParameters(token, building.id)
      .then(({ parameters }) => {
        if (!live) return
        const address = typeof parameters['identity.address'] === 'string' ? parameters['identity.address'] : ''
        setAddressBase(address)
        setAddressDraft(address)
        setAddressReady(true)
      })
      .catch(() => { if (live) setSaveError('Could not load this building’s address. Reopen the building to retry.') })
    return () => { live = false }
  }, [token, building.id])

  // Load building assets and their initial parameters
  useEffect(() => {
    let canceled = false

    async function load() {
      setInitialLoading(true)
      try {
        const loadedAssets = await getBuildingAssets(token, building.id)
        if (canceled) return
        setAssets(loadedAssets)
        setOpenAssetId(loadedAssets[0] ? String(loadedAssets[0].id) : '')

        const entries = await Promise.all(
          loadedAssets.map(async (a) => {
            try {
              const r = await getAssetParameters(token, a.id)
              return [a.id, r.parameters] as const
            } catch {
              return [a.id, {}] as const
            }
          })
        )
        if (canceled) return
        setParamDrafts(Object.fromEntries(entries))
      } finally {
        if (!canceled) setInitialLoading(false)
      }
    }

    void load()
    return () => {
      canceled = true
    }
  }, [token, building.id])

  // Profile sources: workspace datasets and the building's stored profiles (empty lists when unavailable).
  useEffect(() => {
    let canceled = false
    getDatasets(token)
      .then((rows) => !canceled && setDatasets(rows))
      .catch(() => !canceled && setDatasets([]))
    getBuildingProfiles(token, building.id)
      .then((rows) => !canceled && setStoredProfiles(rows))
      .catch(() => !canceled && setStoredProfiles([]))
    return () => {
      canceled = true
    }
  }, [token, building.id])

  // Forecasts an asset can be linked to (an empty list when unavailable).
  useEffect(() => {
    let canceled = false
    listForecastTasks(undefined, token)
      .then((rows) => !canceled && setForecastTasks(rows))
      .catch(() => !canceled && setForecastTasks([]))
    return () => {
      canceled = true
    }
  }, [token])

  const enabledTypes = useMemo(() => new Set(assets.map((a) => a.asset_type)), [assets])

  const availableToAdd = useMemo(
    () => ASSET_DEFINITIONS.filter((d) => !enabledTypes.has(d.assetType)),
    [enabledTypes]
  )

  const demandIntensity =
    (building.heating_demand_kwh_m2_yr ?? 0) +
    (building.cooling_demand_kwh_m2_yr ?? 0) +
    (building.electricity_demand_kwh_m2_yr ?? 0)
  const annualDemandMwh = (demandIntensity * building.floor_area_m2) / 1000

  async function handleAddAsset(def: AssetDefinition) {
    setAddMenuOpen(false)
    setCreatingType(def.assetType)
    try {
      const created = await createAsset(token, {
        name: def.label,
        asset_type: def.assetType,
        capacity_kw: def.defaultCapacityKw,
        storage_kwh: def.defaultStorageKwh,
        efficiency: def.defaultEfficiency,
        building_id: building.id,
      })
      const nextAssets = [...assets, created]
      setAssets(nextAssets)
      onAssetsUpdatedRef.current?.(building.id, nextAssets)
      try {
        const r = await getAssetParameters(token, created.id)
        setParamDrafts((p) => ({ ...p, [created.id]: r.parameters }))
      } catch {
        setParamDrafts((p) => ({ ...p, [created.id]: {} }))
      }
      setSection(embedded ? `asset-${created.id}` : 'assets')
      setOpenAssetId(String(created.id))
    } finally {
      setCreatingType(null)
    }
  }

  async function handleDeleteAsset(asset: Asset) {
    setDeletingId(asset.id)
    try {
      await deleteAsset(token, asset.id)
      const nextAssets = assets.filter((a) => a.id !== asset.id)
      setAssets(nextAssets)
      onAssetsUpdatedRef.current?.(building.id, nextAssets)
      setParamDrafts((prev) => {
        const { [asset.id]: _, ...rest } = prev
        return rest
      })
      setDirtyIds((prev) => new Set([...prev].filter((id) => id !== asset.id)))
      setOpenAssetId('')
      if (embedded) setSection('building')
    } finally {
      setDeletingId(null)
    }
  }

  async function handleSave() {
    setSaving(true)
    setSaveError(null)
    try {
      if (nameChanged) {
        const updated = await updateBuilding(token, building.id, { name: nameDraft.trim() })
        setNameBase(updated.name)
        setNameDraft(updated.name)
        onBuildingUpdated?.(updated)
      }
      if (addressChanged) {
        const response = await setBuildingParameters(token, building.id, { 'identity.address': addressDraft.trim() })
        const address = String(response.parameters['identity.address'] ?? '')
        setAddressBase(address)
        setAddressDraft(address)
      }
      const saved = await Promise.all(
        [...dirtyIds].map(async (id) => {
          const r = await setAssetParameters(token, id, paramDrafts[id] ?? {})
          return [id, r.parameters] as const
        })
      )
      setParamDrafts((p) => ({ ...p, ...Object.fromEntries(saved) }))
      setDirtyIds(new Set())
    } catch (err) {
      setSaveError(err instanceof Error ? `Could not save: ${err.message}` : 'Could not save the changes.')
    } finally {
      setSaving(false)
    }
  }

  /** A forecast task created or updated by a run from this panel replaces its entry in the list. */
  function saveForecastTask(task: ForecastTask) {
    setForecastTasks((prev) => [...(prev ?? []).filter((t) => t.id !== task.id), task])
  }

  /** Stores (or with null removes) the asset's reference and takes the value back from what the backend holds. */
  async function attachSource(asset: Asset, key: string, ref: SourceRef | null) {
    const stored = await setAssetParameters(token, asset.id, { [key]: ref })
    setParamDrafts((p) => ({ ...p, [asset.id]: { ...(p[asset.id] ?? {}), [key]: stored.parameters[key] ?? null } }))
  }

  function handleParamChange(asset: Asset, field: FieldDef, raw: string) {
    const v = parseFloat(raw)
    if (Number.isNaN(v)) return
    setParamDrafts((p) => ({
      ...p,
      [asset.id]: { ...(p[asset.id] ?? {}), [paramKey(field)]: v },
    }))
    setDirtyIds((prev) => new Set(prev).add(asset.id))
  }

  function stopCanvasScrollPropagation(event: WheelEvent | TouchEvent) {
    event.stopPropagation()
  }

  /**
   * Uploads a CSV file, or a workspace dataset's file, as the building's
   * profile: the backend stores it per year and scoped experiments read their run year.
   */
  async function applyProfile(kind: BuildingProfileKind, source: { dataset: Dataset } | { file: File }) {
    const patch = (next: Partial<ProfileSlot>) => setProfileSlots((slots) => ({ ...slots, [kind]: { ...slots[kind], ...next } }))
    patch({ applying: true, error: null })
    try {
      const file =
        'file' in source
          ? source.file
          : new File([await downloadDataset(source.dataset.id, token)], `${source.dataset.name}.csv`, { type: 'text/csv' })
      const uploaded = await (kind === 'pv' ? uploadPvProfile : uploadDemandProfile)(token, building.id, file)
      setStoredProfiles((prev) => [
        ...(prev ?? []).filter((p) => p.kind !== kind || p.year !== uploaded.year),
        { kind, year: uploaded.year, row_count: uploaded.row_count },
      ])
      patch({
        applied:
          'dataset' in source
            ? { datasetId: source.dataset.id, origin: source.dataset.name, year: uploaded.year }
            : { datasetId: null, origin: source.file.name, year: uploaded.year },
      })
    } catch (err) {
      patch({ error: err instanceof Error ? err.message : `Failed to apply the ${kind === 'pv' ? 'PV' : 'demand'} profile` })
    } finally {
      patch({ applying: false })
    }
  }

  const addAssetMenu = (
    <DropdownMenu open={addMenuOpen} onOpenChange={setAddMenuOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={availableToAdd.length === 0 || creatingType !== null}
          className="shrink-0"
        >
          {creatingType ? <Spinner variant="ring" size="xs" ariaLabel="Adding asset" /> : <Plus aria-hidden />}
          Add asset
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {availableToAdd.map((def) => (
          <DropdownMenuItem
            key={def.assetType}
            disabled={creatingType !== null}
            onSelect={() => void handleAddAsset(def)}
            className="gap-2.5"
          >
            <IconTile size="sm">
              <def.icon />
            </IconTile>
            <Text as="span" size="sm" weight="medium">
              {def.label}
            </Text>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )

  function renderProfile(kind: BuildingProfileKind) {
    const slot = profileSlots[kind]
    return (
      <ProfileSourceField
        title={kind === 'pv' ? 'PV generation profile' : 'Demand profile'}
        kind={kind}
        datasets={datasets}
        stored={storedProfiles}
        applied={slot.applied}
        applying={slot.applying}
        error={slot.error}
        accept=".csv,text/csv"
        onApplyDataset={(dataset) => void applyProfile(kind, { dataset })}
        onUpload={(file) => void applyProfile(kind, { file })}
        forecast={
          <ForecastProfileSource
            kind={kind}
            token={token}
            context={building.name}
            binding={`building:${building.id}:${kind}`}
            datasets={datasets}
            tasks={forecastTasks}
            onTaskSaved={saveForecastTask}
            onDatasetCreated={(dataset) => setDatasets((prev) => [...(prev ?? []), dataset])}
            onImport={(file) => void applyProfile(kind, { file })}
            disabled={slot.applying}
          />
        }
      />
    )
  }

  /** What one installed asset needs configured: its profile source (CSV, dataset or forecast), parameters and removal. */
  function renderAssetBody(asset: Asset, def: AssetDefinition, fields: FieldDef[]) {
    const draft = paramDrafts[asset.id] ?? {}
    const isPv = asset.asset_type === 'SOLAR_PV'
    const sourceSlot = ASSET_SOURCE_SLOTS[asset.asset_type]
    return (
      <>
        {isPv ? (
          <>
            {renderProfile('pv')}
            <Separator />
          </>
        ) : null}
        {sourceSlot ? (
          <>
            <AssetSourceField
              slot={sourceSlot}
              token={token}
              context={`${building.name} · ${asset.name || def.label}`}
              binding={`building:${building.id}:asset:${asset.id}`}
              value={draft[sourceSlot.key]}
              datasets={datasets}
              forecastTasks={forecastTasks}
              onAttach={(ref) => attachSource(asset, sourceSlot.key, ref)}
              onDatasetCreated={(dataset) => setDatasets((prev) => [...(prev ?? []), dataset])}
              onForecastSaved={saveForecastTask}
            />
            <Separator />
          </>
        ) : null}
        {fields.length > 0 ? (
          <div className="flex flex-col gap-1">
            {fields.map((field) => (
              <ParamRow
                key={field.key}
                label={field.label}
                hint={field.hint}
                unit={field.unit || undefined}
                min={field.min}
                max={field.max}
                step={field.step}
                value={String(draft[paramKey(field)] ?? defaultParamValue(asset, field))}
                onChange={(raw) => handleParamChange(asset, field, raw)}
              />
            ))}
          </div>
        ) : (
          <Text size="sm" tone="muted">
            No configurable parameters: this asset runs on fixed system defaults.
          </Text>
        )}

        <div className="flex justify-end">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleDeleteAsset(asset)}
            disabled={deletingId === asset.id}
            className="text-(--danger-foreground) hover:bg-(--danger-surface) hover:text-(--danger-foreground)"
            aria-label={`Remove ${def.label}`}
          >
            <Trash2 aria-hidden />
            {deletingId === asset.id ? 'Removing…' : 'Remove'}
          </Button>
        </div>
      </>
    )
  }

  function assetFields(def: AssetDefinition): FieldDef[] {
    return def.kind === 'pvNode' ? PV_FIELDS : (ASSET_FIELDS[def.kind] ?? [])
  }

  function renderAssetItem(asset: Asset) {
    const def = DEF_BY_TYPE[asset.asset_type]
    if (!def) return null
    const site = siteAssetFromApi(asset)
    const summary = [
      site ? SITE_ASSET_META[site.kind].short : def.label,
      ...(site ? siteAssetFigures(site).map((f) => (f.label === 'COP' ? `COP ${f.value}` : f.value)) : []),
    ].join(' · ')

    return (
      <AccordionItem key={asset.id} value={String(asset.id)}>
        <AccordionTrigger className="gap-3 py-2.5">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <IconTile size="sm">
              <def.icon />
            </IconTile>
            <div className="flex min-w-0 flex-col gap-0.5">
              <Text size="sm" weight="medium" truncate>
                {asset.name || def.label}
              </Text>
              <Text size="xs" mono tone="muted" truncate>
                {summary}
              </Text>
            </div>
          </div>
          {dirtyIds.has(asset.id) ? (
            <Badge variant="warning" size="xs">
              Edited
            </Badge>
          ) : null}
        </AccordionTrigger>
        <AccordionContent className="flex flex-col gap-3 pt-0">{renderAssetBody(asset, def, assetFields(def))}</AccordionContent>
      </AccordionItem>
    )
  }

  const dirtyLabel = dirty
    ? [
        dirtyIds.size > 0 ? `${dirtyIds.size} asset${dirtyIds.size === 1 ? '' : 's'} with unsaved parameters` : null,
        nameChanged ? 'unsaved building name' : null,
      ]
        .filter(Boolean)
        .join(' · ')
    : 'No unsaved changes'
  const statusLine = saveError ? (
    <Text size="xs" role="alert" className="text-(--danger-foreground)" truncate>
      {saveError}
    </Text>
  ) : (
    <Text size="xs" tone="muted" truncate>
      {dirtyLabel}
    </Text>
  )

  const summaryFigures = [
    { label: 'Floor area', value: `${formatNumber(building.floor_area_m2)} m²` },
    { label: 'Floors', value: formatNumber(building.num_floors) },
    { label: 'Built', value: building.construction_year == null ? '—' : String(building.construction_year) },
    {
      label: 'Annual demand',
      value: demandIntensity ? `${formatNumber(annualDemandMwh, annualDemandMwh >= 100 ? 0 : 1)} MWh/yr` : '—',
    },
  ]

  const buildingBadges = (
    <div className="flex flex-wrap items-center gap-1.5">
      <Badge variant="neutral" size="sm">
        {BUILDING_TYPE_LABEL[building.building_type] ?? building.building_type}
      </Badge>
      {building.is_energy_hub ? (
        <Badge variant="brand" size="sm">
          Energy hub
        </Badge>
      ) : null}
      {building.connected_to_network ? null : (
        <Badge variant="warning" size="sm">
          Off-grid
        </Badge>
      )}
    </div>
  )

  // ── Render ────────────────────────────────────────────────────────────────

  const header = (
    <div className="flex shrink-0 items-center justify-between gap-4 px-6 py-4">
      <div className="flex min-w-0 items-center gap-3">
        <IconTile size="lg">
          <Building2 />
        </IconTile>
        <div className="flex min-w-0 flex-col gap-1">
          <DialogTitle asChild>
            <Text as="h2" variant="subheading" weight="semibold" leading="snug" truncate>
              {building.name}
            </Text>
          </DialogTitle>
          {buildingBadges}
        </div>
      </div>
      <Button ref={closeRef} type="button" variant="ghost" size="icon-sm" aria-label="Close" onClick={onClose}>
        <X aria-hidden />
      </Button>
    </div>
  )

  // ── Inline panel: information on top, asset configuration, results below ───

  if (embedded) {
    return (
      <Card
        as="section"
        shadow
        aria-label={`${building.name} details`}
        className="look-scroll flex max-h-full min-h-0 w-full flex-col overflow-hidden border-transparent p-0 text-sm"
      >
        {/* Identity: the building's name (editable) with its type, then where it is and what it is. */}
        <div className="flex shrink-0 flex-col gap-2 p-3.5 pb-3">
          <div className="flex items-start justify-between gap-2">
            <div className="flex min-w-0 flex-1 items-start gap-2">
              <div className="min-w-0 flex-1">
                <Input
                  inputSize="sm"
                  aria-label="Building name"
                  value={nameDraft}
                  onChange={(event) => setNameDraft(event.target.value)}
                  aria-invalid={nameInvalid}
                  className={cn('font-semibold', nameInvalid && 'border-(--danger-border)')}
                />
                {nameInvalid ? <Text size="xs" tone="danger" role="alert">A building needs a name.</Text> : null}
              </div>
              <Badge variant="neutral" size="sm" className="mt-1 shrink-0">
                {BUILDING_TYPE_LABEL[building.building_type] ?? building.building_type}
              </Badge>
            </div>
            <Button type="button" variant="ghost" size="icon-sm" className="shrink-0" aria-label="Close details" onClick={onClose}>
              <X aria-hidden />
            </Button>
          </div>
          <Input
            inputSize="sm"
            aria-label="Address"
            placeholder="Address"
            value={addressDraft}
            disabled={!addressReady}
            onChange={(event) => setAddressDraft(event.target.value)}
          />
          {building.is_energy_hub || !building.connected_to_network ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {building.is_energy_hub ? (
                <Badge variant="brand" size="sm">
                  Energy hub
                </Badge>
              ) : null}
              {building.connected_to_network ? null : (
                <Badge variant="warning" size="sm">
                  Off-grid
                </Badge>
              )}
            </div>
          ) : null}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3.5 pb-3.5" data-testid="building-inspector-scroll">
          <div className="flex flex-col gap-5">
            <FormSection title="Physical">
              <dl className="grid grid-cols-2 gap-x-6 gap-y-3" data-testid="building-summary">
                {summaryFigures.map((figure) => (
                  <div key={figure.label} className="flex flex-col gap-1">
                    <Text as="dt" variant="eyebrow">
                      {figure.label}
                    </Text>
                    <Text as="dd" size="sm" mono weight="medium" className="whitespace-nowrap">
                      {figure.value}
                    </Text>
                  </div>
                ))}
              </dl>
            </FormSection>

            <FormSection title="Configuration">
              <Tabs value={section} onValueChange={(next) => setSection(next as Section)} className="flex min-w-0 flex-col">
                <div className="flex items-end gap-2">
                  <TabsList className="look-scroll min-w-0 flex-1 overflow-x-auto" aria-label="Configuration sections">
                    <TabsTrigger value="building" size="sm">
                      Building
                    </TabsTrigger>
                    {assets.map((asset) => {
                      const def = DEF_BY_TYPE[asset.asset_type]
                      if (!def) return null
                      return (
                        <TabsTrigger key={asset.id} value={`asset-${asset.id}`} size="sm">
                          {def.label}
                          {dirtyIds.has(asset.id) ? (
                            <span role="img" aria-label="Edited" className="size-1.5 rounded-full bg-(--warning-solid)" />
                          ) : null}
                        </TabsTrigger>
                      )
                    })}
                  </TabsList>
                  {initialLoading ? <Spinner size="xs" variant="ring" ariaLabel="Loading parameters..." className="mb-2" /> : addAssetMenu}
                </div>

                <TabsContent value="building" className="flex flex-col gap-6 pt-1">
                  <BuildingInfoForm buildingInfo={info} onChange={setInfo} showIdentity={false} />
                  <FormSection title="Profiles">{renderProfile('demand')}</FormSection>
                </TabsContent>

                {assets.map((asset) => {
                  const def = DEF_BY_TYPE[asset.asset_type]
                  if (!def) return null
                  return (
                    <TabsContent key={asset.id} value={`asset-${asset.id}`} className="flex flex-col gap-3 pt-1">
                      {renderAssetBody(asset, def, assetFields(def))}
                    </TabsContent>
                  )
                })}
              </Tabs>
            </FormSection>

            <FormSection title="Results">
              <BuildingRunResults runs={runs} onOpenRun={onOpenRun} />
            </FormSection>
          </div>
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-(--border-subtle) px-3.5 py-2.5">
          {statusLine}
          <Button type="button" size="sm" className="shrink-0" disabled={!dirty || nameInvalid || saving} onClick={() => void handleSave()}>
            {saving ? 'Saving…' : 'Save changes'}
          </Button>
        </div>
      </Card>
    )
  }

  return (
    <>
      <Button
        type="button"
        variant="bare"
        size="bare"
        aria-label="Close dialog"
        data-slot="building-dialog-backdrop"
        className="fixed inset-0 z-40 bg-black/50"
        onClick={onClose}
      />
      <Dialog
        modal={false}
        open
        onOpenChange={(open) => {
          if (!open) onClose()
        }}
      >
        <DialogContent
          ref={focusTrapRef}
          showCloseButton={false}
          className={cn(
            'h-[calc(100dvh-2.5rem)] max-h-[880px] w-[calc(100vw-2.5rem)] max-w-7xl',
            'flex-col gap-0 overflow-hidden p-0'
          )}
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            closeRef.current?.focus()
          }}
          // The backdrop closes on an outside click. Focus leaving must not: under React's dev double
          // mount the focus trap hands focus back to the opener for a moment, which closed the dialog
          // as soon as it opened from a button that stays on screen (the Inspector's Details).
          onFocusOutside={(event) => event.preventDefault()}
          onTouchMoveCapture={stopCanvasScrollPropagation}
          onWheelCapture={stopCanvasScrollPropagation}
        >
          <DialogDescription className="sr-only">
            Configure building parameters, profiles and energy assets.
          </DialogDescription>

          {/* ── Row 1: header across both columns ── */}
          {header}

          {/* ── Row 2: 3D site pane | configuration ── */}
          <div className="flex min-h-0 flex-1">
            <aside
              aria-label="Building summary"
              className="hidden shrink-0 flex-col overflow-hidden bg-(--surface-subtle) md:flex md:w-1/2 md:rounded-tr-lg lg:w-3/5"
            >
              <BuildingPreview
                className="flex-1"
                listClassName="px-5"
                buildingType={building.building_type}
                floors={building.num_floors}
                assets={assets}
                gridConnected={building.connected_to_network}
              />
              <div className="flex flex-col gap-3 px-5 pt-3 pb-5">
                <Separator />
                <div className="flex flex-wrap items-end gap-x-8 gap-y-3" data-testid="building-summary">
                  {summaryFigures.map((figure) => (
                    <div key={figure.label} className="flex flex-col gap-1">
                      <Text variant="eyebrow">{figure.label}</Text>
                      <Text size="sm" mono weight="medium" className="whitespace-nowrap">
                        {figure.value}
                      </Text>
                    </div>
                  ))}
                </div>
              </div>
            </aside>

            <Tabs
              value={section}
              onValueChange={(v) => setSection(v as Section)}
              className="@container flex min-h-0 min-w-0 flex-1 flex-col"
            >
              <TabsList className="shrink-0 px-6 pt-2">
                <TabsTrigger value="building">Building</TabsTrigger>
                <TabsTrigger value="assets">
                  Energy assets
                  <Badge variant="neutral" size="xs">
                    {assets.length}
                  </Badge>
                </TabsTrigger>
              </TabsList>

              <div
                className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-6 py-5"
                data-testid="building-dialog-scroll-region"
              >
                <TabsContent value="building" className="mt-0">
                  <div className="flex flex-col gap-6">
                    <BuildingInfoForm
                      buildingInfo={info}
                      onChange={setInfo}
                    />
                    <FormSection title="Profiles">{renderProfile('demand')}</FormSection>
                  </div>
                </TabsContent>

                <TabsContent value="assets" className="mt-0">
                  {initialLoading ? (
                    <div className="flex min-h-64 flex-col items-center justify-center gap-3">
                      <Spinner size="md" variant="ring" ariaLabel="Loading parameters..." />
                      <Text size="sm" tone="muted">
                        Loading parameters...
                      </Text>
                    </div>
                  ) : assets.length === 0 ? (
                    <EmptyState
                      icon={<Zap />}
                      title="No energy assets yet"
                      description="Add PV, storage, heat or EV charging to model this building's flexibility."
                      action={addAssetMenu}
                    />
                  ) : (
                    <div className="flex flex-col gap-3">
                      <div className="flex items-center justify-between gap-4">
                        <Text variant="eyebrow" as="h3">
                          Installed assets
                        </Text>
                        {addAssetMenu}
                      </div>
                      <Accordion
                        variant="separated"
                        role="group"
                        aria-label="Energy assets"
                        value={openAssetId}
                        onValueChange={setOpenAssetId}
                      >
                        {assets.map((asset) => renderAssetItem(asset))}
                      </Accordion>
                    </div>
                  )}
                </TabsContent>
              </div>

              {/* ── Footer ───────────────────────────────────────── */}
              <div className="flex shrink-0 items-center justify-between gap-4 border-t border-(--border-subtle) px-6 py-4">
                {statusLine}
                <div className="flex shrink-0 items-center gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={onClose}>
                    Cancel
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={!dirty || saving}
                    onClick={() => void handleSave()}
                  >
                    {saving ? 'Saving…' : 'Save changes'}
                  </Button>
                </div>
              </div>
            </Tabs>
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
