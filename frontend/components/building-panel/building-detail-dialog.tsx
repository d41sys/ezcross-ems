'use client'

import { useEffect, useMemo, useRef, useState, type TouchEvent, type WheelEvent } from 'react'
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
  Badge,
  BoltWorkbenchIcon,
  BuildingEnvIcon,
  Button,
  Card,
  CheckWorkbenchIcon,
  CloseWorkbenchIcon,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Alert,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EditWorkbenchIcon,
  EmptyState,
  EvChargerWorkbenchIcon,
  FlameWorkbenchIcon,
  HeatPumpWorkbenchIcon,
  IconTile,
  Input,
  PeakBatteryIcon,
  PlusWorkbenchIcon,
  Separator,
  SettingsWorkbenchIcon,
  Spinner,
  SunWorkbenchIcon,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  TrashWorkbenchIcon,
  type WorkbenchIcon,
} from '@/components/ui'
import { CHIP_COLORS } from '@/components/energy-system/nodes/building-node'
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
import {
  assetDefinitionFromNumericFields,
  getAssetDefinition,
  listAssetDefinitions,
  validateAssetConfig,
  type AssetTypeDefinition,
  type AssetValidationResult,
} from '@/lib/asset-definitions'
import type { BuildingInfoState } from '@/types/environment-metadata'
import { AssetDefinitionForm } from './asset-definition-form'
import { BuildingInfoForm } from './building-info-form'
import { BuildingPreview } from './building-preview'
import { BuildingRunResults } from './building-run-results'
import { AssetSourceField, ASSET_SOURCE_SLOTS, type SourceRef } from './asset-sources'
import { ForecastProfileSource } from './forecast-profile-source'
import { FormSection, ProfileSourceField, type AppliedProfile } from './config-fields'
import { SITE_ASSET_META, heatPumpCop, siteAssetFigures, siteAssetFromApi } from './site-assets'
import { useFocusTrap } from '@/hooks/use-focus-trap'
import { reverseGeocode } from '@/lib/api/site-map'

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
  /** Optional fallback map coordinates (e.g. the environment centre) when the building has no pin yet. */
  mapLocation?: { latitude: number | null; longitude: number | null } | null
}

type Section = 'building' | 'assets'

/** One profile kind's upload from this dialog. */
interface ProfileSlot {
  applied: AppliedProfile | null
  applying: boolean
  error: string | null
}

const ASSETS_FAILED = 'The energy assets of this building could not be loaded. Close the building and open it again to retry.'

const IDLE_PROFILE: ProfileSlot = { applied: null, applying: false, error: null }

interface AssetCatalogueEntry {
  assetType: string
  label: string
  shortLabel: string
  chipStyle: { background: string; color: string }
  icon: WorkbenchIcon
  defaultCapacityKw: number
  defaultStorageKwh?: number | null
  defaultEfficiency?: number | null
  creatable: boolean
}

// ── Catalogue ─────────────────────────────────────────────────────────────────

const DEFAULT_CHIP_STYLE = { background: 'var(--surface-subtle)', color: 'var(--text-muted)' }

const VISUAL_META_BY_TYPE: Record<
  string,
  {
    label?: string
    chipKey?: keyof typeof CHIP_COLORS
    icon: WorkbenchIcon
    defaultCapacityKw?: number
    defaultStorageKwh?: number | null
    defaultEfficiency?: number | null
  }
> = {
  SOLAR_PV: { label: 'Solar PV', chipKey: 'PV', icon: SunWorkbenchIcon, defaultCapacityKw: 10 },
  SOLAR_THERMAL: { chipKey: 'PV', icon: SunWorkbenchIcon },
  BATTERY: {
    label: 'Battery',
    chipKey: 'BESS',
    icon: PeakBatteryIcon,
    defaultCapacityKw: 20,
    defaultStorageKwh: 40,
    defaultEfficiency: 0.95,
  },
  HEAT_PUMP: {
    label: 'Heat pump',
    chipKey: 'HP',
    icon: HeatPumpWorkbenchIcon,
    defaultCapacityKw: 12,
    defaultEfficiency: 0.35,
  },
  BOILER: { label: 'Boiler', chipKey: 'Boiler', icon: FlameWorkbenchIcon, defaultCapacityKw: 20, defaultEfficiency: 0.9 },
  EV_CHARGER: { label: 'EV charger', chipKey: 'EV', icon: EvChargerWorkbenchIcon, defaultCapacityKw: 11 },
  THERMAL_STORAGE: { chipKey: 'HP', icon: HeatPumpWorkbenchIcon },
  CHP: { chipKey: 'Boiler', icon: FlameWorkbenchIcon },
  P2X: { icon: BoltWorkbenchIcon },
}

function toCatalogueEntry(def: AssetTypeDefinition): AssetCatalogueEntry {
  const visual = VISUAL_META_BY_TYPE[def.type]
  return {
    assetType: def.type,
    label: visual?.label ?? def.label,
    shortLabel: def.shortLabel,
    chipStyle: visual?.chipKey ? (CHIP_COLORS[visual.chipKey] ?? DEFAULT_CHIP_STYLE) : DEFAULT_CHIP_STYLE,
    icon: visual?.icon ?? BoltWorkbenchIcon,
    defaultCapacityKw: visual?.defaultCapacityKw ?? def.defaultCapacityKw ?? 10,
    defaultStorageKwh: visual?.defaultStorageKwh ?? def.defaultStorageKwh,
    defaultEfficiency: visual?.defaultEfficiency ?? def.defaultEfficiency,
    creatable: def.creatable !== false,
  }
}

/** PV sizing next to its generation profile (the shared schema has no PV fields). */
const PV_FIELDS: FieldDef[] = [
  { key: 'capacity_kw', label: 'Peak capacity', unit: 'kWp', min: 1, max: 100000, step: 1 },
  { key: 'pv_factor', label: 'PV factor', unit: '×', min: 0, max: 5, step: 0.01, hint: 'Scales the generation profile' },
]

const BUILDING_TYPE_LABEL: Record<string, string> = Object.fromEntries(
  BUILDING_TYPES.map((t) => [t.value, t.label])
)

const BESS_INSPECTOR_DEFAULTS: Record<string, number> = {
  cycle_limit_per_day: 1,
  battery_use: 100,
  initial_soc: 50,
  soc_max: 95,
  soc_min: 10,
  end_soc: 50,
  ramp_rate_kw: 0,
  charge_efficiency: 95,
  discharge_efficiency: 95,
}

function paramKey(fieldKey: string) {
  return `assets.${fieldKey}`
}

/**
 * Resolves the `AssetTypeDefinition` rendered inside the building inspector.
 * Legacy building-panel asset types keep their persisted `assets.*` field schemas,
 * while newer or custom-registered asset types render directly from the registry.
 */
function resolveInspectorDefinition(asset: Asset): AssetTypeDefinition | undefined {
  const assetType = asset.asset_type.toUpperCase()
  const registryDef = getAssetDefinition(assetType)

  if (assetType === 'SOLAR_PV') {
    return assetDefinitionFromNumericFields({
      type: 'SOLAR_PV',
      label: 'Solar PV',
      shortLabel: 'PV',
      carrier: 'electricity',
      description: registryDef?.description ?? 'Solar PV sizing parameters.',
      fields: PV_FIELDS,
      defaults: { capacity_kw: asset.capacity_kw, pv_factor: 1 },
    })
  }

  if (assetType === 'BATTERY' || assetType === 'BESS') {
    return assetDefinitionFromNumericFields({
      type: 'BATTERY',
      label: 'Battery',
      shortLabel: 'BESS',
      carrier: 'electricity',
      description: registryDef?.description ?? 'Battery storage parameters.',
      fields: ASSET_FIELDS.bessNode ?? [],
      defaults: {
        ...BESS_INSPECTOR_DEFAULTS,
        ...(asset.efficiency != null && {
          charge_efficiency: +(asset.efficiency * 100).toFixed(2),
          discharge_efficiency: +(asset.efficiency * 100).toFixed(2),
        }),
        storage_kwh: asset.storage_kwh ?? 40,
        battery_rate: asset.capacity_kw,
      },
      crossFieldRules: [
        {
          id: 'soc_min_lte_soc_max',
          fields: ['soc_min', 'soc_max'],
          validate: (values) => {
            const minSoc = Number(values.soc_min)
            const maxSoc = Number(values.soc_max)
            if (minSoc > maxSoc) {
              return `SoC min (${minSoc} %) cannot exceed SoC max (${maxSoc} %)`
            }
            return null
          },
        },
        {
          id: 'initial_soc_within_bounds',
          fields: ['soc_min', 'soc_max', 'initial_soc'],
          validate: (values) => {
            const minSoc = Number(values.soc_min)
            const maxSoc = Number(values.soc_max)
            const initialSoc = Number(values.initial_soc)
            if (minSoc <= maxSoc && (initialSoc < minSoc || initialSoc > maxSoc)) {
              return `Initial SoC (${initialSoc} %) must be between SoC min (${minSoc} %) and SoC max (${maxSoc} %)`
            }
            return null
          },
        },
      ],
    })
  }

  if (assetType === 'HEAT_PUMP') {
    return assetDefinitionFromNumericFields({
      type: 'HEAT_PUMP',
      label: 'Heat pump',
      shortLabel: 'HP',
      carrier: 'heat',
      description: registryDef?.description ?? 'Heat pump operating parameters.',
      fields: ASSET_FIELDS.heatPumpNode ?? [],
      defaults: {
        capacity_kw: asset.capacity_kw,
        efficiency: heatPumpCop(asset.efficiency ?? 0.35),
        ramp_rate_kw: 0,
      },
    })
  }

  if (assetType === 'BOILER') {
    const eff = asset.efficiency ?? 0.9
    return assetDefinitionFromNumericFields({
      type: 'BOILER',
      label: 'Boiler',
      shortLabel: 'Boiler',
      carrier: 'heat',
      description: registryDef?.description ?? 'Boiler operating parameters.',
      fields: ASSET_FIELDS.boilerNode ?? [],
      defaults: {
        capacity_kw: asset.capacity_kw,
        efficiency: eff <= 1 ? eff * 100 : eff,
      },
    })
  }

  if (assetType === 'EV_CHARGER') {
    return assetDefinitionFromNumericFields({
      type: 'EV_CHARGER',
      label: 'EV charger',
      shortLabel: 'EV',
      carrier: 'mobility',
      description: registryDef?.description ?? 'EV charger operating parameters.',
      fields: ASSET_FIELDS.evChargerNode ?? [],
      defaults: {
        capacity_kw: asset.capacity_kw,
      },
    })
  }

  return registryDef
}

function extractAssetFieldValues(
  definition: AssetTypeDefinition,
  draft: Readonly<Record<string, unknown>>,
): Record<string, unknown> {
  const values: Record<string, unknown> = {}
  for (const field of definition.fields) {
    const storedKey = paramKey(field.key)
    values[field.key] = Object.prototype.hasOwnProperty.call(draft, storedKey)
      ? draft[storedKey]
      : field.defaultValue
  }
  return values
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
  mapLocation,
}: BuildingDetailDialogProps) {
  // Controlled by the environment page; falls back to local state so the fields always respond.
  const [localInfo, setLocalInfo] = useState(buildingInfo)
  const info = onBuildingInfoChange ? buildingInfo : localInfo
  const setInfo = onBuildingInfoChange ?? setLocalInfo
  const [assets, setAssets] = useState<Asset[]>([])
  const [paramDrafts, setParamDrafts] = useState<Record<number, Record<string, unknown>>>({})
  const [dirtyIds, setDirtyIds] = useState<ReadonlySet<number>>(new Set())
  /** Assets edited since the last save started. */
  const editedIdsRef = useRef(new Set<number>())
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
  const [editingIdentity, setEditingIdentity] = useState<{ field: 'name' | 'address'; before: string } | null>(null)
  const [creatingType, setCreatingType] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [initialLoading, setInitialLoading] = useState(true)
  /** The asset list could not be read: "none installed" would be wrong. */
  const [assetsFailed, setAssetsFailed] = useState(false)
  /** Assets whose stored settings could not be read: a form of defaults would pass for them. */
  const [unreadAssetIds, setUnreadAssetIds] = useState<ReadonlySet<number>>(new Set())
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
  const [prevBuildingKey, setPrevBuildingKey] = useState(`${building.id}:${building.name}`)
  const buildingKey = `${building.id}:${building.name}`
  if (prevBuildingKey !== buildingKey) {
    setPrevBuildingKey(buildingKey)
    setNameBase(building.name)
    setNameDraft(building.name)
  }
  const [prevBuildingId, setPrevBuildingId] = useState(building.id)
  if (prevBuildingId !== building.id) {
    setPrevBuildingId(building.id)
    setAddressReady(false)
  }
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

  // Auto-resolve street address from the building's current map position (falling back to the site centre).
  const resolvedLat = building.latitude ?? mapLocation?.latitude ?? null
  const resolvedLon = building.longitude ?? mapLocation?.longitude ?? null
  const lastCoordsRef = useRef<string | null>(null)
  useEffect(() => {
    if (!addressReady || resolvedLat == null || resolvedLon == null) return
    const coordKey = `${building.id}:${resolvedLat.toFixed(5)},${resolvedLon.toFixed(5)}`
    const coordsMoved = lastCoordsRef.current !== null && lastCoordsRef.current.startsWith(`${building.id}:`) && lastCoordsRef.current !== coordKey
    lastCoordsRef.current = coordKey
    if (addressBase.trim() !== '' && !coordsMoved) return

    const controller = new AbortController()
    void reverseGeocode(resolvedLat, resolvedLon, controller.signal)
      .then((resolved) => {
        if (!resolved || controller.signal.aborted) return
        setAddressBase(resolved)
        setAddressDraft(resolved)
        void setBuildingParameters(token, building.id, { 'identity.address': resolved }).catch(() => {})
      })
      .catch(() => {})
    return () => controller.abort()
  }, [addressReady, addressBase, building.id, resolvedLat, resolvedLon, token])

  // Load building assets and their initial parameters
  useEffect(() => {
    let canceled = false

    async function load() {
      setInitialLoading(true)
      try {
        const loadedAssets = await getBuildingAssets(token, building.id).catch(() => null)
        if (canceled) return
        setAssetsFailed(loadedAssets === null)
        if (loadedAssets === null) {
          setAssets([])
          return
        }
        setAssets(loadedAssets)
        setOpenAssetId(!embedded && loadedAssets[0] ? String(loadedAssets[0].id) : '')

        const entries = await Promise.all(
          loadedAssets.map(async (a) => {
            try {
              const r = await getAssetParameters(token, a.id)
              return [a.id, r.parameters] as const
            } catch {
              return [a.id, null] as const
            }
          })
        )
        if (canceled) return
        setParamDrafts(Object.fromEntries(entries.map(([id, parameters]) => [id, parameters ?? {}])))
        setUnreadAssetIds(new Set(entries.filter(([, parameters]) => parameters === null).map(([id]) => id)))
      } finally {
        if (!canceled) setInitialLoading(false)
      }
    }

    void load()
    return () => {
      canceled = true
    }
  }, [token, building.id, embedded])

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

  const enabledTypes = useMemo(() => new Set(assets.map((a) => a.asset_type.toUpperCase())), [assets])

  const catalogue = listAssetDefinitions().map(toCatalogueEntry)
  const availableToAdd = catalogue.filter((d) => d.creatable && !enabledTypes.has(d.assetType))

  const invalidAssetIds = useMemo(() => {
    const invalid = new Set<number>()
    for (const asset of assets) {
      if (!dirtyIds.has(asset.id)) continue
      const formDef = resolveInspectorDefinition(asset)
      if (!formDef) continue
      const fieldValues = extractAssetFieldValues(formDef, paramDrafts[asset.id] ?? {})
      const result = validateAssetConfig(formDef, fieldValues)
      if (!result.valid) {
        invalid.add(asset.id)
      }
    }
    return invalid
  }, [assets, dirtyIds, paramDrafts])

  const hasInvalidAssets = invalidAssetIds.size > 0

  const demandIntensity =
    (building.heating_demand_kwh_m2_yr ?? 0) +
    (building.cooling_demand_kwh_m2_yr ?? 0) +
    (building.electricity_demand_kwh_m2_yr ?? 0)
  const annualDemandMwh = (demandIntensity * building.floor_area_m2) / 1000

  async function handleAddAsset(def: AssetCatalogueEntry) {
    setAddMenuOpen(false)
    setCreatingType(def.assetType)
    setSaveError(null)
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
        setUnreadAssetIds((ids) => new Set(ids).add(created.id))
      }
      setSection('assets')
      setOpenAssetId(String(created.id))
    } catch (err) {
      setSaveError(
        err instanceof Error
          ? `Could not add ${def.label}: ${err.message}`
          : `Could not add ${def.label}.`,
      )
    } finally {
      setCreatingType(null)
    }
  }

  async function handleDeleteAsset(asset: Asset) {
    setDeletingId(asset.id)
    setSaveError(null)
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
    } catch (err) {
      setSaveError(err instanceof Error ? `Could not remove ${asset.name}: ${err.message}` : `Could not remove ${asset.name}.`)
    } finally {
      setDeletingId(null)
    }
  }

  async function handleSave() {
    if (hasInvalidAssets) {
      setSaveError('Fix invalid asset parameters before saving.')
      return
    }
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
      const sent = paramDrafts
      editedIdsRef.current.clear()
      const saved = await Promise.all(
        [...dirtyIds].map(async (id) => {
          const r = await setAssetParameters(token, id, paramDrafts[id] ?? {})
          return [id, r.parameters] as const
        })
      )
      // What was typed while this was being saved stays, and stays unsaved.
      setParamDrafts((p) => ({
        ...p,
        ...Object.fromEntries(
          saved.map(([id, stored]) => [
            id,
            {
              ...stored,
              ...Object.fromEntries(Object.entries(p[id] ?? {}).filter(([key, value]) => value !== sent[id]?.[key])),
            },
          ]),
        ),
      }))
      setDirtyIds(new Set(editedIdsRef.current))
      setEditingIdentity(null)
      if (saved.length > 0) {
        // Saving parameters can change an asset's size. The save stands if reading it back fails.
        const nextAssets = await getBuildingAssets(token, building.id).catch(() => null)
        if (nextAssets) {
          setAssets(nextAssets)
          onAssetsUpdatedRef.current?.(building.id, nextAssets)
        }
      }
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

  function handleAssetValuesChange(
    asset: Asset,
    definition: AssetTypeDefinition,
    nextRawValues: Record<string, unknown>,
    validation: AssetValidationResult,
  ) {
    setParamDrafts((prev) => {
      const currentDraft = prev[asset.id] ?? {}
      const updatedDraft: Record<string, unknown> = { ...currentDraft }
      for (const field of definition.fields) {
        const storedKey = paramKey(field.key)
        const currentValue = Object.prototype.hasOwnProperty.call(currentDraft, storedKey)
          ? currentDraft[storedKey]
          : field.defaultValue
        const nextRaw = nextRawValues[field.key]
        const nextStored = validation.fieldErrors[field.key] === undefined && validation.values[field.key] !== undefined
          ? validation.values[field.key]
          : nextRaw
        if (nextStored !== currentValue) {
          updatedDraft[storedKey] = nextStored
        }
      }
      return {
        ...prev,
        [asset.id]: updatedDraft,
      }
    })
    editedIdsRef.current.add(asset.id)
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
          disabled={availableToAdd.length === 0 || creatingType !== null || assetsFailed}
          className="shrink-0 border-(--border-default) bg-(--surface-bg)"
        >
          {creatingType ? <Spinner variant="ring" size="xs" ariaLabel="Adding asset" /> : <PlusWorkbenchIcon aria-hidden="true" />}
          Add asset
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="shadow-none">
        {availableToAdd.map((def) => (
          <DropdownMenuItem
            key={def.assetType}
            disabled={creatingType !== null}
            onSelect={() => void handleAddAsset(def)}
            className="gap-2.5"
          >
            <span
              aria-hidden="true"
              className="flex size-5 shrink-0 items-center justify-center rounded-[5px]"
              style={def.chipStyle}
            >
              <def.icon className="size-3.5" />
            </span>
            <Text as="span" size="xs" weight="medium">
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
  function renderAssetBody(asset: Asset, def: AssetCatalogueEntry, formDef: AssetTypeDefinition) {
    if (unreadAssetIds.has(asset.id)) {
      return (
        <Alert
          variant="danger"
          size="compact"
          description="The stored settings of this asset could not be loaded. Close the building and open it again to retry."
        />
      )
    }
    const draft = paramDrafts[asset.id] ?? {}
    const isPv = asset.asset_type === 'SOLAR_PV'
    const sourceSlot = ASSET_SOURCE_SLOTS[asset.asset_type]
    const sources = (
      <>
        {isPv ? renderProfile('pv') : null}
        {sourceSlot ? (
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
        ) : null}
      </>
    )
    const fieldValues = extractAssetFieldValues(formDef, draft)
    const settings = (
      <AssetDefinitionForm
        definition={formDef}
        values={fieldValues}
        showHeader={false}
        showSections={formDef.fields.some((field) => Boolean(field.section))}
        showAllErrors={invalidAssetIds.has(asset.id)}
        compact
        onValuesChange={(nextRaw, nextValidation) =>
          handleAssetValuesChange(asset, formDef, nextRaw, nextValidation)
        }
      />
    )
    return (
      <>
        {embedded ? (
          <>
            <FormSection title="Equipment settings">{settings}</FormSection>
            {isPv || sourceSlot ? <FormSection title="Data sources">{sources}</FormSection> : null}
          </>
        ) : (
          <>
            {sources}
            {isPv || sourceSlot ? <Separator /> : null}
            {settings}
          </>
        )}
      </>
    )
  }

  function renderAssetItem(asset: Asset) {
    const formDef = resolveInspectorDefinition(asset)
    if (!formDef) return null
    const def = toCatalogueEntry(formDef)
    const site = siteAssetFromApi(asset)
    const summary = [
      site ? SITE_ASSET_META[site.kind].short : def.shortLabel,
      ...(site ? siteAssetFigures(site).map((f) => (f.label === 'COP' ? `COP ${f.value}` : f.value)) : []),
    ].join(' · ')

    const removeButton = (
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        onClick={() => void handleDeleteAsset(asset)}
        disabled={deletingId === asset.id}
        className="size-7 shrink-0 rounded-[6px] text-(--text-muted) hover:bg-(--danger-surface) hover:text-(--danger-foreground) [&_svg]:size-3.5"
        aria-label={`Remove ${def.label}`}
        title={`Remove ${def.label}`}
      >
        {deletingId === asset.id ? (
          <Spinner variant="ring" size="xs" ariaLabel={`Removing ${def.label}`} />
        ) : (
          <TrashWorkbenchIcon aria-hidden="true" />
        )}
      </Button>
    )

    return (
      <AccordionItem
        key={asset.id}
        value={String(asset.id)}
        className={embedded ? 'overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg) transition-colors duration-150 hover:border-(--border-default)' : undefined}
      >
        <AccordionTrigger
          action={removeButton}
          className={cn(
            'min-w-0 gap-2.5 py-2.5',
            embedded && 'pr-1.5 pl-3 py-2.5',
          )}
        >
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <span
              aria-hidden="true"
              className="flex size-7 shrink-0 items-center justify-center rounded-md"
              style={def.chipStyle}
            >
              <def.icon className="size-3.5" />
            </span>
            <div className="flex min-w-0 flex-col gap-0.5">
              <Text size="xs" weight="semibold" truncate>
                {asset.name || def.label}
              </Text>
              <Text size="xs" mono tone="muted" className="text-[11px]" truncate>
                {summary}
              </Text>
            </div>
          </div>
          {invalidAssetIds.has(asset.id) ? (
            <Badge variant="danger" size="xs">
              Invalid
            </Badge>
          ) : dirtyIds.has(asset.id) ? (
            <Badge variant="warning" size="xs">
              Edited
            </Badge>
          ) : null}
        </AccordionTrigger>
        <AccordionContent className={cn('flex flex-col gap-3', embedded && 'gap-3.5 px-3 py-3')}>
          {renderAssetBody(asset, def, formDef)}
        </AccordionContent>
      </AccordionItem>
    )
  }

  const dirtyLabel = dirty
    ? [
        dirtyIds.size > 0 ? `${dirtyIds.size} asset${dirtyIds.size === 1 ? '' : 's'} with unsaved parameters` : null,
        nameChanged ? 'unsaved building name' : null,
        addressChanged ? 'unsaved address' : null,
      ]
        .filter(Boolean)
        .join(' · ')
    : 'No unsaved changes'
  const statusLine = saveError ? (
    <Text size="xs" role="alert" className="text-(--danger-foreground)" truncate>
      {saveError}
    </Text>
  ) : hasInvalidAssets ? (
    <Text size="xs" role="alert" className="text-(--danger-foreground)" truncate>
      Fix invalid asset parameters before saving.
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

  function renderIdentityField(field: 'name' | 'address') {
    const isName = field === 'name'
    const label = isName ? 'Building name' : 'Address'
    const editing = editingIdentity?.field === field ? editingIdentity : null
    const draft = isName ? nameDraft : addressDraft
    const setDraft = isName ? setNameDraft : setAddressDraft
    const invalid = isName && nameInvalid
    return (
      <div className={cn('group/id flex min-w-0 items-center gap-1', editing && 'flex-1')}>
        {editing ? (
          <Input
            autoFocus
            inputSize="sm"
            aria-label={label}
            placeholder={label}
            value={draft}
            disabled={saving}
            onChange={(event) => setDraft(event.target.value)}
            aria-invalid={invalid}
            className={cn('min-w-0', isName && 'font-semibold', invalid && 'border-(--danger-border)')}
            onKeyDown={(event) => {
              if (event.key !== 'Escape' && event.key !== 'Enter') return
              if (event.nativeEvent.isComposing || (event.key === 'Enter' && invalid)) return
              event.preventDefault()
              event.stopPropagation()
              if (event.key === 'Escape') setDraft(editing.before)
              event.currentTarget.parentElement?.querySelector('button')?.focus()
              setEditingIdentity(null)
            }}
          />
        ) : (
          <Text
            as={isName ? 'h2' : 'span'}
            size={isName ? 'sm' : 'xs'}
            weight={isName ? 'semibold' : undefined}
            tone={isName ? undefined : 'muted'}
            title={draft || undefined}
            truncate
          >
            {draft || (addressReady ? 'No address set' : 'Address')}
          </Text>
        )}
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className={cn(
            'size-6 shrink-0 rounded-[5px] text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3',
            !editing && 'opacity-0 transition-opacity duration-150 group-focus-within/id:opacity-100 group-hover/id:opacity-100 [@media(hover:none)]:opacity-100',
          )}
          aria-label={`${editing ? 'Done editing' : 'Edit'} ${label.toLowerCase()}`}
          title={`${editing ? 'Done editing' : 'Edit'} ${label.toLowerCase()}`}
          disabled={saving || (!isName && !addressReady)}
          onClick={() => {
            if (!editing) setEditingIdentity({ field, before: draft })
            else if (!invalid) setEditingIdentity(null)
          }}
        >
          {editing ? <CheckWorkbenchIcon aria-hidden="true" /> : <EditWorkbenchIcon aria-hidden="true" />}
        </Button>
      </div>
    )
  }

  // ── Render ────────────────────────────────────────────────────────────────

  const header = (
    <div className="flex shrink-0 items-center justify-between gap-4 px-6 py-4">
      <div className="flex min-w-0 items-center gap-3">
        <IconTile size="lg">
          <BuildingEnvIcon aria-hidden="true" />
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
        <CloseWorkbenchIcon aria-hidden="true" />
      </Button>
    </div>
  )

  // ── Inline panel: information on top, asset configuration, results below ───

  if (embedded) {
    return (
      <Card
        as="section"
        aria-label={`${building.name} details`}
        className="flex h-full max-h-full min-h-0 w-full flex-col overflow-clip rounded-xl border border-(--border-default) bg-(--surface-bg) p-0 text-xs shadow-none"
      >
        <div className="flex shrink-0 items-start gap-2.5 border-b border-(--border-subtle) px-4 py-3">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <BuildingEnvIcon className="size-4" />
          </span>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <div className="flex min-w-0 items-center gap-1.5">
              {renderIdentityField('name')}
              <Badge variant="neutral" size="xs" className="shrink-0">
                {BUILDING_TYPE_LABEL[building.building_type] ?? building.building_type}
              </Badge>
            </div>
            {nameInvalid ? <Text size="xs" tone="danger" role="alert">A building needs a name.</Text> : null}
            {renderIdentityField('address')}
            {building.is_energy_hub || !building.connected_to_network ? (
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                {building.is_energy_hub ? (
                  <Badge variant="brand" size="xs">
                    Energy hub
                  </Badge>
                ) : null}
                {building.connected_to_network ? null : (
                  <Badge variant="warning" size="xs">
                    Off-grid
                  </Badge>
                )}
              </div>
            ) : null}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="-mr-1 size-7 shrink-0 rounded-[6px] text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3.5"
            aria-label="Close details"
            onClick={onClose}
          >
            <CloseWorkbenchIcon aria-hidden="true" />
          </Button>
        </div>

        <div
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          data-testid="building-inspector-scroll"
        >
          <div className="flex flex-col gap-4">
            <FormSection title="Physical">
              <dl className="grid grid-cols-2 gap-2" data-testid="building-summary">
                {summaryFigures.map((figure) => (
                  <div
                    key={figure.label}
                    className="flex flex-col gap-0.5 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2"
                  >
                    <Text as="dt" variant="caption" tone="muted">
                      {figure.label}
                    </Text>
                    <Text as="dd" size="sm" weight="semibold" className="whitespace-nowrap tabular-nums text-(--text-default)">
                      {figure.value}
                    </Text>
                  </div>
                ))}
              </dl>
            </FormSection>

            <section aria-label="Energy assets" className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <Text as="h3" variant="eyebrow">
                    Energy assets
                  </Text>
                  {!assetsFailed && (
                    <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                      {assets.length}
                    </span>
                  )}
                </div>
                {!initialLoading && addAssetMenu}
              </div>
              {initialLoading ? (
                <Spinner size="xs" variant="ring" ariaLabel="Loading parameters..." />
              ) : assetsFailed ? (
                <Alert variant="danger" size="compact" description={ASSETS_FAILED} />
              ) : assets.length ? (
                <Accordion variant="separated" className="gap-2" value={openAssetId} onValueChange={setOpenAssetId}>
                  {assets.map(renderAssetItem)}
                </Accordion>
              ) : (
                <div className="rounded-md border border-dashed border-(--border-subtle) px-3 py-3 text-center">
                  <Text size="xs" tone="muted">No energy assets installed.</Text>
                </div>
              )}
            </section>

            <Accordion variant="separated">
              <AccordionItem
                value="building"
                className="overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg) transition-colors duration-150 hover:border-(--border-default)"
              >
                <AccordionTrigger className="px-3 py-2.5 text-xs font-medium hover:bg-(--surface-subtle)/60 data-[state=open]:bg-(--surface-subtle)/60">
                  <span className="flex items-center gap-2">
                    <SettingsWorkbenchIcon className="size-3.5 text-(--text-muted)" aria-hidden="true" />
                    <span>Building settings</span>
                  </span>
                </AccordionTrigger>
                <AccordionContent className="flex flex-col gap-3.5 px-3 py-3">
                  <BuildingInfoForm buildingInfo={info} onChange={setInfo} showIdentity={false} />
                  {renderProfile('demand')}
                </AccordionContent>
              </AccordionItem>
            </Accordion>

            <FormSection title="Results">
              <BuildingRunResults runs={runs} onOpenRun={onOpenRun} />
            </FormSection>
          </div>
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span
              aria-hidden="true"
              className={cn(
                'size-1.5 shrink-0 rounded-full',
                saveError || hasInvalidAssets ? 'bg-(--danger-solid)' : dirty ? 'bg-(--warning-solid)' : 'bg-(--text-muted)/40',
              )}
            />
            {statusLine}
          </div>
          <Button type="button" size="sm" className="shrink-0" disabled={!dirty || nameInvalid || hasInvalidAssets || saving} onClick={() => void handleSave()}>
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
          className="h-[calc(100dvh-2.5rem)] max-h-[880px] w-[calc(100vw-2.5rem)] max-w-7xl"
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
                  {!assetsFailed && (
                    <Badge variant="neutral" size="xs">
                      {assets.length}
                    </Badge>
                  )}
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
                  ) : assetsFailed ? (
                    <Alert variant="danger" description={ASSETS_FAILED} />
                  ) : assets.length === 0 ? (
                    <EmptyState
                      icon={<BoltWorkbenchIcon aria-hidden="true" />}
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
                    disabled={!dirty || hasInvalidAssets || saving}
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
