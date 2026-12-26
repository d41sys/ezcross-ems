'use client'

import type { BuildingInfoState } from '@/types/environment-metadata'

import { useCallback, useEffect, useState } from 'react'
import { Building2, Star, Plus } from '@/components/ui/solar-icons'
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui'
import {
  Alert,
  Badge,
  Button,
  Card,
  Collapse,
  CardContent,
  EmptyState,
  Input,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'
import { Field, FieldLabel, FieldDescription } from '@/components/ui'
import {
  getLecParameters,
  setLecParameters,
  getBuildings,
  getBuildingAssets,
  createBuilding,
  addBuildingToLec,
  type Asset,
  type LEC,
  type Building,
} from '@/lib/api/environments'
import { useEnvironmentEditorStore } from '@/stores/environment-editor-store'
import { BuildingDetailDialog } from '@/components/building-panel/building-detail-dialog'

const LEC_TYPE_OPTIONS = [
  { value: 'REC', label: 'REC' },
  { value: 'CEC', label: 'CEC' },
  { value: 'informal', label: 'Informal' },
] as const

const ASSET_BADGE_LABELS: Record<string, string> = {
  SOLAR_PV: 'Solar PV',
  BATTERY: 'Battery',
  HEAT_PUMP: 'Heat pump',
  BOILER: 'Boiler',
  EV_CHARGER: 'EV charger',
}

function assetBadgeLabel(assetType: string): string {
  return ASSET_BADGE_LABELS[assetType] ?? assetType.replaceAll('_', ' ')
}

interface LecDetailDialogProps {
  lec: LEC
  envId: number
  token: string
  onClose: () => void
  onLecUpdated?: () => void
  /** Environment building settings, edited in the building dialog opened from this LEC. */
  buildingInfo?: BuildingInfoState
  onBuildingInfoChange?: (info: BuildingInfoState) => void
}

export function LecDetailDialog({ lec, envId, token, onClose, onLecUpdated, buildingInfo, onBuildingInfoChange }: LecDetailDialogProps) {
  const [tab, setTab] = useState<'parameters' | 'buildings'>('buildings')
  const [params, setParams] = useState<Record<string, unknown>>({})
  const [paramsFailed, setParamsFailed] = useState(false)
  const [buildings, setBuildings] = useState<Building[]>([])
  const [buildingsFailed, setBuildingsFailed] = useState(false)
  const [buildingAssetsById, setBuildingAssetsById] = useState<Record<number, Asset[]>>({})
  const [saving, setSaving] = useState(false)
  const [addingBuilding, setAddingBuilding] = useState(false)
  const [buildingDraft, setBuildingDraft] = useState({ name: '', floorArea: '100' })
  const { selectedBuildingId, setSelectedBuildingId } = useEnvironmentEditorStore()
  useEffect(() => {
    let cancelled = false

    getLecParameters(token, lec.id)
      .then((r) => {
        if (cancelled) return
        setParams(r.parameters)
        setParamsFailed(false)
      })
      .catch(() => {
        if (cancelled) return
        setParams({})
        setParamsFailed(true)
      })

    getBuildings(token, envId)
      .then(async (all) => {
        const lecBuildings = all.filter((b) => lec.building_ids.includes(b.id))
        if (cancelled) return
        setBuildings(lecBuildings)
        setBuildingsFailed(false)

        const assetEntries = await Promise.all(
          lecBuildings.map(async (building) => {
            try {
              const assets = await getBuildingAssets(token, building.id)
              return [building.id, assets] as const
            } catch {
              return [building.id, []] as const
            }
          }),
        )
        if (!cancelled) setBuildingAssetsById(Object.fromEntries(assetEntries))
      })
      .catch(() => {
        if (!cancelled) {
          setBuildings([])
          setBuildingsFailed(true)
          setBuildingAssetsById({})
        }
      })

    return () => {
      cancelled = true
    }
  }, [lec.id, lec.building_ids, envId, token])

  async function handleSaveParams() {
    setSaving(true)
    try {
      await setLecParameters(token, lec.id, params)
      onLecUpdated?.()
    } finally {
      setSaving(false)
    }
  }

  async function handleAddBuilding() {
    const name = buildingDraft.name.trim()
    const floorArea = Number(buildingDraft.floorArea)
    if (!name || Number.isNaN(floorArea) || floorArea <= 0) return
    try {
      const building = await createBuilding(token, envId, {
        name,
        building_type: 'RESIDENTIAL',
        floor_area_m2: floorArea,
      })
      await addBuildingToLec(token, lec.id, building.id)
      setBuildings((prev) => [...prev, building])
      setBuildingAssetsById((prev) => ({ ...prev, [building.id]: [] }))
      setBuildingDraft({ name: '', floorArea: '100' })
      setAddingBuilding(false)
      onLecUpdated?.()
    } catch (error) {
      if (error instanceof Error) {
        window.alert(`Failed to add building: ${error.message}`)
      }
    }
  }

  function handleBuildingUpdated(updated: Building) {
    setBuildings((prev) =>
      prev.map((building) =>
        building.id === updated.id
          ? updated
          : updated.is_energy_hub
            ? { ...building, is_energy_hub: false }
            : building,
      ),
    )
    onLecUpdated?.()
  }

  const handleBuildingAssetsUpdated = useCallback((buildingId: number, assets: Asset[]) => {
    setBuildingAssetsById((prev) => ({ ...prev, [buildingId]: assets }))
    onLecUpdated?.()
  }, [onLecUpdated])

  const selectedBuilding = buildings.find((b) => b.id === selectedBuildingId) ?? null

  return (
    <>
      <Dialog open onOpenChange={(open) => !open && onClose()}>
        <DialogContent
          size="xl"
          className="h-[min(52rem,calc(100dvh-2rem))] max-w-6xl"
        >
          <DialogHeader className="border-b border-(--border-default) px-6 py-5 pr-14">
            <div className="flex min-w-0 items-center gap-2">
              <DialogTitle className="truncate text-lg">{lec.name}</DialogTitle>
              <Badge variant="success" size="sm" className="shrink-0">
                Energy community
              </Badge>
            </div>
            <DialogDescription className="sr-only">
              Manage energy community parameters, buildings, and building assets.
            </DialogDescription>
          </DialogHeader>
          <Tabs
            value={tab}
            onValueChange={(value) => setTab(value as 'parameters' | 'buildings')}
            className="flex min-h-0 flex-1 flex-col"
          >
            <TabsList className="shrink-0 px-6">
              <TabsTrigger value="buildings">Buildings</TabsTrigger>
              <TabsTrigger value="parameters">Parameters</TabsTrigger>
            </TabsList>

            <DialogBody className="px-6 py-5">
              <TabsContent value="buildings" className="m-0">
                <div className="flex flex-col gap-4">
                  <div className="flex items-center justify-between gap-3">
                    <Text size="sm" tone="soft">
                      <Text as="span" mono>{buildings.length}</Text> building{buildings.length !== 1 ? 's' : ''}
                    </Text>
                    <Button size="sm" variant="outline" onClick={() => setAddingBuilding(true)}>
                      <Plus data-icon="inline-start" />
                      Add building
                    </Button>
                  </div>
                <Collapse open={addingBuilding} lazy className="-mt-4" innerClassName="pt-4">
                  <Card>
                    <CardContent className="grid items-end gap-4 pt-5 md:grid-cols-[minmax(0,1fr)_10rem_auto]">
                      <Input
                        id="new-building-name"
                        label="Building name"
                        value={buildingDraft.name}
                        onChange={(event) =>
                          setBuildingDraft((prev) => ({ ...prev, name: event.target.value }))
                        }
                        placeholder="Library"
                      />
                      <Input
                        id="new-building-floor-area"
                        label="Floor area"
                        type="number"
                        stepper
                        unit="m²"
                        min={1}
                        step={10}
                        value={buildingDraft.floorArea}
                        onChange={(event) =>
                          setBuildingDraft((prev) => ({ ...prev, floorArea: event.target.value }))
                        }
                      />
                      <div className="flex items-center gap-2">
                        <Button type="button" variant="ghost" size="sm" onClick={() => setAddingBuilding(false)}>
                          Cancel
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          onClick={() => void handleAddBuilding()}
                          disabled={!buildingDraft.name.trim()}
                        >
                          Create building
                        </Button>
                      </div>
                    </CardContent>
                  </Card>
                </Collapse>
                <Table framed>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Name</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead className="text-right">Area m²</TableHead>
                      <TableHead>Assets</TableHead>
                      <TableHead>Hub</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {buildings.map((b) => (
                      <TableRow
                        key={b.id}
                        role="button"
                        tabIndex={0}
                        className="cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                        onClick={() => setSelectedBuildingId(b.id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault()
                            setSelectedBuildingId(b.id)
                          }
                        }}
                      >
                        <TableCell>{b.name}</TableCell>
                        <TableCell>{b.building_type}</TableCell>
                        <TableCell numeric>{b.floor_area_m2}</TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {(buildingAssetsById[b.id] ?? []).map((asset) => (
                              <Badge key={asset.id} variant="info" size="sm">
                                {assetBadgeLabel(asset.asset_type)}
                              </Badge>
                            ))}
                            {(buildingAssetsById[b.id] ?? []).length === 0 && (
                              <Text size="sm" tone="soft">None</Text>
                            )}
                          </div>
                        </TableCell>
                        <TableCell>
                          {b.is_energy_hub && (
                            <Star className="h-4 w-4 text-(--warning-solid)" fill="currentColor" aria-label="Energy hub" />
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                    {buildings.length === 0 && (
                      <TableRow>
                        <TableCell colSpan={5} className="p-0">
                          <EmptyState
                            size="compact"
                            icon={<Building2 className="size-4" />}
                            title={buildingsFailed ? 'Buildings could not be loaded' : 'No buildings yet'}
                            description={
                              buildingsFailed
                                ? 'Close this dialog and open it again in a moment.'
                                : 'Add a building to start sharing assets in this community.'
                            }
                          />
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
                </div>
              </TabsContent>

              <TabsContent value="parameters" className="m-0">
                <div className="flex max-w-sm flex-col gap-4">
                  {paramsFailed ? (
                    <Alert
                      variant="danger"
                      title="Parameters could not be loaded"
                      description="Saving is off so the stored values stay as they are. Close this dialog and open it again in a moment."
                    />
                  ) : null}
                  <Field>
                    <FieldLabel htmlFor="lec-community-type">Energy community type</FieldLabel>
                    <Select
                      value={String(params['lec.type'] ?? 'informal')}
                      onValueChange={(value) => setParams({ ...params, 'lec.type': value })}
                    >
                      <SelectTrigger id="lec-community-type">
                        <SelectValue placeholder="Select type" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectGroup>
                          {LEC_TYPE_OPTIONS.map((option) => (
                            <SelectItem key={option.value} value={option.value}>
                              {option.label}
                            </SelectItem>
                          ))}
                        </SelectGroup>
                      </SelectContent>
                    </Select>
                    <FieldDescription>
                      REC and CEC match EU energy-community categories; informal is for early planning.
                    </FieldDescription>
                  </Field>
                  <Input
                    id="lec-transformer-kw"
                    label="Transformer capacity"
                    type="number"
                    stepper
                    unit="kW"
                    min={0}
                    step={10}
                    value={Number(params['lec.transformer_kw'] ?? 0)}
                    onChange={(e) =>
                      setParams({ ...params, 'lec.transformer_kw': Number(e.target.value) })
                    }
                  />
                  <Input
                    id="lec-tariff-zone"
                    label="Tariff zone"
                    value={String(params['lec.tariff_zone'] ?? '')}
                    onChange={(e) =>
                      setParams({ ...params, 'lec.tariff_zone': e.target.value })
                    }
                    placeholder="NL-1"
                  />
                  <div>
                    <Button size="sm" onClick={() => void handleSaveParams()} loading={saving} disabled={paramsFailed}>
                      {saving ? 'Saving...' : 'Save parameters'}
                    </Button>
                  </div>
                </div>
              </TabsContent>
            </DialogBody>
          </Tabs>
        </DialogContent>
      </Dialog>

      {selectedBuilding && (
        <BuildingDetailDialog
          building={selectedBuilding}
          token={token}
          onBuildingUpdated={handleBuildingUpdated}
          onAssetsUpdated={handleBuildingAssetsUpdated}
          onClose={() => setSelectedBuildingId(null)}
          buildingInfo={buildingInfo}
          onBuildingInfoChange={onBuildingInfoChange}
        />
      )}
    </>
  )
}
