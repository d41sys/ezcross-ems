'use client'

import { useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileJson,
  Globe,
  RefreshCw,
  Search,
  ShieldCheck,
  Upload,
} from '@/components/ui/solar-icons'

import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  CodeBlock,
  EmptyState,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  Link,
  PageHeader,
  Select,
  SelectContent,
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
  Textarea,
  toast,
  useFilePicker,
} from '@/components/ui'
import {
  exportEnvironmentToNgsiLd,
  getEnvironments,
  importNgsiLdEnvironment,
  pushEnvironmentToNgsiLdBroker,
  queryNgsiLdTemporal,
  validateNgsiLdBundle,
  type Environment,
  type NgsiLdExportResponse,
  type NgsiLdImportResponse,
  type NgsiLdPushResponse,
  type NgsiLdTemporalQueryResponse,
  type NgsiLdValidationResponse,
} from '@/lib/api'

const SAMPLE_NGSI_LD_BUNDLE = JSON.stringify(
  {
    '@context': [
      'https://smart-data-models.github.io/data-models/context.jsonld',
      'https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.8.jsonld',
    ],
    entities: [
      {
        id: 'urn:ngsi-ld:EnergyCommunity:campus-demo',
        type: 'EnergyCommunity',
        name: { type: 'Property', value: 'TU/e NGSI-LD Sample Site' },
        country: { type: 'Property', value: 'NL' },
        environmentType: { type: 'Property', value: 'LEC' },
        location: {
          type: 'GeoProperty',
          value: { type: 'Point', coordinates: [5.4907, 51.4486] },
        },
        hasBuilding: {
          type: 'Relationship',
          object: 'urn:ngsi-ld:Building:campus-b1',
        },
      },
      {
        id: 'urn:ngsi-ld:Building:campus-b1',
        type: 'Building',
        name: { type: 'Property', value: 'Flux Building' },
        buildingType: { type: 'Property', value: 'OFFICE' },
        floorArea: { type: 'Property', value: 2400, unitCode: 'MTK' },
        refSite: {
          type: 'Relationship',
          object: 'urn:ngsi-ld:EnergyCommunity:campus-demo',
        },
        hasPhotovoltaicDevice: {
          type: 'Relationship',
          object: 'urn:ngsi-ld:PhotovoltaicDevice:campus-pv1',
        },
      },
      {
        id: 'urn:ngsi-ld:PhotovoltaicDevice:campus-pv1',
        type: 'PhotovoltaicDevice',
        assetType: { type: 'Property', value: 'SOLAR_PV' },
        name: { type: 'Property', value: 'Rooftop PV' },
        nominalPower: { type: 'Property', value: 85, unitCode: 'KWT' },
        refSite: {
          type: 'Relationship',
          object: 'urn:ngsi-ld:EnergyCommunity:campus-demo',
        },
        refBuilding: {
          type: 'Relationship',
          object: 'urn:ngsi-ld:Building:campus-b1',
        },
      },
    ],
  },
  null,
  2,
)

function parseJsonObject(raw: string): Record<string, unknown> {
  const parsed: unknown = JSON.parse(raw)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('NGSI-LD payload must be a JSON object containing @context and entities.')
  }
  return parsed as Record<string, unknown>
}

export function NgsiLdWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken

  // Environments list
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [loadedToken, setLoadedToken] = useState<string | null>(null)
  const [selectedEnvId, setSelectedEnvId] = useState<string>('')
  const loadingEnvs = status === 'loading' || (Boolean(token) && loadedToken !== token)

  // Export & Push tab
  const [exporting, setExporting] = useState(false)
  const [exportResult, setExportResult] = useState<NgsiLdExportResponse | null>(null)
  const [exportError, setExportError] = useState<string | null>(null)
  const [pushBrokerUrl, setPushBrokerUrl] = useState('')
  const [pushTenant, setPushTenant] = useState('')
  const [pushing, setPushing] = useState(false)
  const [pushResult, setPushResult] = useState<NgsiLdPushResponse | null>(null)
  const [pushError, setPushError] = useState<string | null>(null)

  // Validate & Import tab
  const [bundleText, setBundleText] = useState(SAMPLE_NGSI_LD_BUNDLE)
  const [importNameOverride, setImportNameOverride] = useState('')
  const [validating, setValidating] = useState(false)
  const [validationResult, setValidationResult] = useState<NgsiLdValidationResponse | null>(null)
  const [validationError, setValidationError] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)
  const [importResult, setImportResult] = useState<NgsiLdImportResponse | null>(null)
  const [importError, setImportError] = useState<string | null>(null)

  // Temporal Query tab
  const [temporalBrokerUrl, setTemporalBrokerUrl] = useState('')
  const [temporalEntityId, setTemporalEntityId] = useState('urn:ngsi-ld:Building:001')
  const [temporalAttribute, setTemporalAttribute] = useState('activePower')
  const [temporalStartDate, setTemporalStartDate] = useState('2026-04-01T00:00:00Z')
  const [temporalEndDate, setTemporalEndDate] = useState('2026-04-02T00:00:00Z')
  const [temporalTenant, setTemporalTenant] = useState('')
  const [queryingTemporal, setQueryingTemporal] = useState(false)
  const [temporalResult, setTemporalResult] = useState<NgsiLdTemporalQueryResponse | null>(null)
  const [temporalError, setTemporalError] = useState<string | null>(null)

  const filePicker = useFilePicker({
    accept: '.json,.jsonld,application/json,application/ld+json',
    inputLabel: 'Upload NGSI-LD JSON-LD bundle',
    maxSize: 5 * 1024 * 1024,
    onSelect: (file) => {
      void file.text().then((text) => {
        setBundleText(text)
        setValidationResult(null)
        setValidationError(null)
        setImportResult(null)
        setImportError(null)
        toast.success(`Loaded ${file.name}`)
      })
    },
  })

  useEffect(() => {
    if (status === 'loading' || !token) return
    let cancelled = false
    void getEnvironments(token)
      .then((envs) => {
        if (cancelled) return
        setEnvironments(envs)
        if (envs.length > 0) {
          setSelectedEnvId((prev) => prev || String(envs[0].id))
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return
        const msg = err instanceof Error ? err.message : 'Failed to load environments'
        setExportError(msg)
      })
      .finally(() => {
        if (!cancelled) setLoadedToken(token)
      })
    return () => {
      cancelled = true
    }
  }, [token, status])

  const exportedJson = useMemo(
    () => (exportResult ? JSON.stringify(exportResult.bundle, null, 2) : ''),
    [exportResult],
  )

  const temporalStats = useMemo(() => {
    if (!temporalResult || temporalResult.points.length === 0) return null
    const values = temporalResult.points.map((p) => p.value)
    const min = Math.min(...values)
    const max = Math.max(...values)
    const mean = values.reduce((acc, v) => acc + v, 0) / values.length
    return { min, max, mean }
  }, [temporalResult])

  async function handleExport() {
    if (!token || !selectedEnvId) return
    setExporting(true)
    setExportError(null)
    setPushResult(null)
    setPushError(null)
    try {
      const data = await exportEnvironmentToNgsiLd(Number(selectedEnvId), token)
      setExportResult(data)
      toast.success(`Exported ${data.entity_count} NGSI-LD entities`)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Export failed'
      setExportError(msg)
      setExportResult(null)
    } finally {
      setExporting(false)
    }
  }

  function handleCopyExport() {
    if (!exportedJson) return
    void navigator.clipboard.writeText(exportedJson).then(() => {
      toast.success('Copied NGSI-LD JSON-LD bundle to clipboard')
    })
  }

  function handleDownloadExport() {
    if (!exportResult || !exportedJson) return
    const blob = new Blob([exportedJson], { type: 'application/ld+json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `environment-${exportResult.environment_id}.jsonld`
    link.click()
    URL.revokeObjectURL(url)
  }

  async function handlePushToBroker() {
    if (!token || !selectedEnvId) return
    setPushing(true)
    setPushError(null)
    setPushResult(null)
    try {
      const res = await pushEnvironmentToNgsiLdBroker(
        Number(selectedEnvId),
        {
          brokerUrl: pushBrokerUrl.trim() || undefined,
          tenant: pushTenant.trim() || undefined,
        },
        token,
      )
      setPushResult(res)
      toast.success(`Upserted ${res.upserted_count} entities to NGSI-LD broker`)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Context broker upsert failed'
      setPushError(msg)
    } finally {
      setPushing(false)
    }
  }

  async function handleValidate() {
    if (!token) return
    setValidating(true)
    setValidationError(null)
    setValidationResult(null)
    try {
      const parsed = parseJsonObject(bundleText)
      const res = await validateNgsiLdBundle(parsed, token)
      setValidationResult(res)
      if (res.valid) {
        toast.success(`Valid NGSI-LD bundle (${res.entity_count} entities)`)
      } else {
        toast.error(`Validation found ${res.errors.length} error(s)`)
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Invalid JSON-LD bundle'
      setValidationError(msg)
    } finally {
      setValidating(false)
    }
  }

  async function handleImport() {
    if (!token) return
    setImporting(true)
    setImportError(null)
    setImportResult(null)
    try {
      const parsed = parseJsonObject(bundleText)
      const res = await importNgsiLdEnvironment(
        {
          bundle: parsed,
          nameOverride: importNameOverride.trim() || undefined,
        },
        token,
      )
      setImportResult(res)
      toast.success(`Imported environment "${res.name}"`)
      const updatedEnvs = await getEnvironments(token)
      setEnvironments(updatedEnvs)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to import NGSI-LD bundle'
      setImportError(msg)
    } finally {
      setImporting(false)
    }
  }

  async function handleQueryTemporal() {
    if (!token) return
    setQueryingTemporal(true)
    setTemporalError(null)
    setTemporalResult(null)
    try {
      const res = await queryNgsiLdTemporal(
        {
          brokerUrl: temporalBrokerUrl.trim() || undefined,
          entityId: temporalEntityId.trim(),
          attribute: temporalAttribute.trim(),
          startDate: temporalStartDate.trim(),
          endDate: temporalEndDate.trim(),
          tenant: temporalTenant.trim() || undefined,
        },
        token,
      )
      setTemporalResult(res)
      toast.success(`Retrieved ${res.point_count} temporal observations`)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Temporal broker query failed'
      setTemporalError(msg)
    } finally {
      setQueryingTemporal(false)
    }
  }

  return (
    <DashboardPageShell>
      <div className="space-y-6">
        <PageHeader
          title="NGSI-LD Interoperability"
          description="ETSI GS CIM 009 v1.8 & FIWARE Smart Data Models exchange for digital-twin environments and IoE Context Brokers."
        />

        <Tabs defaultValue="export" className="space-y-4">
          <TabsList>
            <TabsTrigger value="export">Export & Broker Push</TabsTrigger>
            <TabsTrigger value="import">Validate & Import Bundle</TabsTrigger>
            <TabsTrigger value="temporal">Temporal IoE Query</TabsTrigger>
          </TabsList>

          {/* ── Tab 1: Export & Broker Push ─────────────────────────────────── */}
          <TabsContent value="export" className="space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <FileJson size={16} aria-hidden="true" />
                    Export Environment to NGSI-LD v1.8
                  </CardTitle>
                  <CardDescription>
                    Serialize a persisted Environment, its Buildings, and Multi-Energy Assets into ETSI GS CIM 009 JSON-LD.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <Field>
                    <FieldLabel>Environment</FieldLabel>
                    <Select
                      value={selectedEnvId}
                      onValueChange={setSelectedEnvId}
                      disabled={loadingEnvs || environments.length === 0}
                    >
                      <SelectTrigger>
                        <SelectValue
                          placeholder={
                            loadingEnvs
                              ? 'Loading environments…'
                              : 'Select an environment'
                          }
                        />
                      </SelectTrigger>
                      <SelectContent>
                        {environments.map((env) => (
                          <SelectItem key={env.id} value={String(env.id)}>
                            {env.name} ({env.country})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <FieldDescription>
                      Includes site geo-location, buildings, and Smart Data Models devices.
                    </FieldDescription>
                  </Field>

                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      onClick={() => void handleExport()}
                      disabled={!selectedEnvId || exporting}
                    >
                      <RefreshCw size={14} className="mr-1.5" aria-hidden="true" />
                      {exporting ? 'Exporting…' : 'Export JSON-LD'}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={handleCopyExport}
                      disabled={!exportResult}
                    >
                      <Copy size={14} className="mr-1.5" aria-hidden="true" />
                      Copy JSON-LD
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={handleDownloadExport}
                      disabled={!exportResult}
                    >
                      <Download size={14} className="mr-1.5" aria-hidden="true" />
                      Download .jsonld
                    </Button>
                  </div>

                  {exportError && (
                    <Alert variant="danger">
                      <AlertTitle>Export failed</AlertTitle>
                      <AlertDescription>{exportError}</AlertDescription>
                    </Alert>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Globe size={16} aria-hidden="true" />
                    Push to NGSI-LD Context Broker
                  </CardTitle>
                  <CardDescription>
                    Batch upsert entities via <code>POST /ngsi-ld/v1/entityOperations/upsert</code> to Orion-LD, Scorpio, or Stellio.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <Field>
                    <FieldLabel htmlFor="push-broker-url">Context Broker URL</FieldLabel>
                    <Input
                      id="push-broker-url"
                      placeholder="https://broker.ioe.digires.eu (optional if NGSI_LD_BROKER_URL is set)"
                      value={pushBrokerUrl}
                      onChange={(e) => setPushBrokerUrl(e.target.value)}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="push-tenant">NGSILD-Tenant (optional)</FieldLabel>
                    <Input
                      id="push-tenant"
                      placeholder="tue_living_lab"
                      value={pushTenant}
                      onChange={(e) => setPushTenant(e.target.value)}
                    />
                  </Field>

                  <Button
                    type="button"
                    onClick={() => void handlePushToBroker()}
                    disabled={!selectedEnvId || pushing}
                  >
                    <Upload size={14} className="mr-1.5" aria-hidden="true" />
                    {pushing ? 'Pushing…' : 'Upsert Entities to Broker'}
                  </Button>

                  {pushError && (
                    <Alert variant="danger">
                      <AlertTitle>Broker push failed</AlertTitle>
                      <AlertDescription>{pushError}</AlertDescription>
                    </Alert>
                  )}

                  {pushResult && (
                    <Alert variant="success">
                      <AlertTitle>
                        Upserted {pushResult.upserted_count} entities (HTTP {pushResult.status_code})
                      </AlertTitle>
                      <AlertDescription>
                        Target: {pushResult.broker_url}
                        {pushResult.tenant ? ` · Tenant: ${pushResult.tenant}` : ''}
                      </AlertDescription>
                    </Alert>
                  )}
                </CardContent>
              </Card>
            </div>

            {exportResult ? (
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">
                    Exported Bundle — {exportResult.environment_name}
                  </CardTitle>
                  <CardDescription>
                    {exportResult.entity_count} ETSI GS CIM 009 entities generated
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline">
                      Total Entities: {exportResult.entity_count}
                    </Badge>
                    {Object.entries(exportResult.entity_types).map(([etype, count]) => (
                      <Badge key={etype} variant="info">
                        {etype}: {count}
                      </Badge>
                    ))}
                  </div>
                  <CodeBlock
                    code={exportedJson}
                    language="json"
                    filename={`environment-${exportResult.environment_id}.jsonld`}
                    bodyClassName="max-h-[420px] overflow-auto"
                  />
                </CardContent>
              </Card>
            ) : (
              <EmptyState
                icon={<FileJson size={20} />}
                title="No bundle exported yet"
                description="Select an environment above and click Export JSON-LD to inspect its Smart Data Models entities."
              />
            )}
          </TabsContent>

          {/* ── Tab 2: Validate & Import Bundle ────────────────────────────── */}
          <TabsContent value="import" className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <ShieldCheck size={16} aria-hidden="true" />
                  Validate & Import NGSI-LD JSON-LD Bundle
                </CardTitle>
                <CardDescription>
                  Verify ETSI GS CIM 009 syntax, WGS84 coordinates, and relationship integrity before importing as a persisted Environment.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {filePicker.input}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Text as="span" tone="muted" className="text-xs">
                    Paste JSON-LD below or upload a <code>.jsonld</code> / <code>.json</code> file.
                  </Text>
                  <div className="flex gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={filePicker.open}
                    >
                      <Upload size={14} className="mr-1.5" aria-hidden="true" />
                      Upload .jsonld
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        setBundleText(SAMPLE_NGSI_LD_BUNDLE)
                        setValidationResult(null)
                        setValidationError(null)
                      }}
                    >
                      Load Sample
                    </Button>
                  </div>
                </div>

                {filePicker.error && (
                  <Alert variant="danger">
                    <AlertDescription>{filePicker.error}</AlertDescription>
                  </Alert>
                )}

                <Textarea
                  value={bundleText}
                  onChange={(e) => setBundleText(e.target.value)}
                  rows={14}
                  className="font-mono text-xs"
                  aria-label="NGSI-LD JSON-LD bundle payload"
                />

                <div className="grid gap-4 md:grid-cols-2">
                  <Field>
                    <FieldLabel htmlFor="import-name-override">
                      Environment Name Override (optional)
                    </FieldLabel>
                    <Input
                      id="import-name-override"
                      placeholder="Leave blank to use site entity name"
                      value={importNameOverride}
                      onChange={(e) => setImportNameOverride(e.target.value)}
                    />
                  </Field>
                </div>

                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => void handleValidate()}
                    disabled={validating || !bundleText.trim()}
                  >
                    <ShieldCheck size={14} className="mr-1.5" aria-hidden="true" />
                    {validating ? 'Validating…' : 'Validate Bundle'}
                  </Button>
                  <Button
                    type="button"
                    onClick={() => void handleImport()}
                    disabled={importing || !bundleText.trim()}
                  >
                    <Database size={14} className="mr-1.5" aria-hidden="true" />
                    {importing ? 'Importing…' : 'Import as New Environment'}
                  </Button>
                </div>

                {validationError && (
                  <Alert variant="danger">
                    <AlertTitle>Validation error</AlertTitle>
                    <AlertDescription>{validationError}</AlertDescription>
                  </Alert>
                )}

                {validationResult && (
                  <div className="space-y-3 rounded-lg border border-(--border-default) p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      {validationResult.valid ? (
                        <Badge variant="success">
                          <CheckCircle2 size={12} className="mr-1" aria-hidden="true" />
                          Valid ETSI NGSI-LD v1.8
                        </Badge>
                      ) : (
                        <Badge variant="danger">
                          <AlertTriangle size={12} className="mr-1" aria-hidden="true" />
                          Invalid ({validationResult.errors.length} error
                          {validationResult.errors.length === 1 ? '' : 's'})
                        </Badge>
                      )}
                      <Badge variant="outline">
                        Entities: {validationResult.entity_count}
                      </Badge>
                      {Object.entries(validationResult.entity_types).map(([etype, count]) => (
                        <Badge key={etype} variant="info">
                          {etype}: {count}
                        </Badge>
                      ))}
                    </div>

                    {validationResult.errors.length > 0 && (
                      <div className="space-y-1.5">
                        <Text as="p" className="text-xs font-semibold text-(--danger-solid)">
                          Errors
                        </Text>
                        <ul className="space-y-1 text-xs">
                          {validationResult.errors.map((err, idx) => (
                            <li
                              key={`${err.code}-${err.path}-${idx}`}
                              className="rounded border border-(--border-subtle) px-2.5 py-1.5"
                            >
                              <span className="font-mono font-semibold">{err.path}</span>{' '}
                              <Badge variant="danger" size="sm">
                                {err.code}
                              </Badge>{' '}
                              <span>{err.message}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {validationResult.warnings.length > 0 && (
                      <div className="space-y-1.5">
                        <Text as="p" className="text-xs font-semibold text-(--warning-solid)">
                          Warnings
                        </Text>
                        <ul className="space-y-1 text-xs">
                          {validationResult.warnings.map((warn, idx) => (
                            <li
                              key={`${warn.code}-${warn.path}-${idx}`}
                              className="rounded border border-(--border-subtle) px-2.5 py-1.5"
                            >
                              <span className="font-mono font-semibold">{warn.path}</span>{' '}
                              <Badge variant="warning" size="sm">
                                {warn.code}
                              </Badge>{' '}
                              <span>{warn.message}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                )}

                {importError && (
                  <Alert variant="danger">
                    <AlertTitle>Import failed</AlertTitle>
                    <AlertDescription>{importError}</AlertDescription>
                  </Alert>
                )}

                {importResult && (
                  <Alert variant="success">
                    <AlertTitle>Environment imported — {importResult.name}</AlertTitle>
                    <AlertDescription className="space-y-2">
                      <div>
                        Created Environment #{importResult.environment_id} ({importResult.country}) with{' '}
                        {importResult.buildings_created} building(s) and {importResult.assets_created}{' '}
                        asset(s).
                      </div>
                      {importResult.warnings.length > 0 && (
                        <ul className="list-disc pl-4 text-xs">
                          {importResult.warnings.map((w, i) => (
                            <li key={i}>{w}</li>
                          ))}
                        </ul>
                      )}
                      <div>
                        <Link
                          href={`/environments/${importResult.environment_id}`}
                          className="inline-flex items-center gap-1 font-medium underline"
                        >
                          Open Environment #{importResult.environment_id}
                          <ExternalLink size={12} aria-hidden="true" />
                        </Link>
                      </div>
                    </AlertDescription>
                  </Alert>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          {/* ── Tab 3: Temporal IoE Query ───────────────────────────────────── */}
          <TabsContent value="temporal" className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Search size={16} aria-hidden="true" />
                  Query NGSI-LD Temporal Telemetry
                </CardTitle>
                <CardDescription>
                  Fetch chronological observations from <code>GET /ngsi-ld/v1/temporal/entities/&#123;id&#125;</code> without synthetic fallback.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid gap-4 md:grid-cols-2">
                  <Field>
                    <FieldLabel htmlFor="temporal-broker-url">Context Broker URL</FieldLabel>
                    <Input
                      id="temporal-broker-url"
                      placeholder="https://broker.ioe.digires.eu (or server default)"
                      value={temporalBrokerUrl}
                      onChange={(e) => setTemporalBrokerUrl(e.target.value)}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="temporal-tenant">NGSILD-Tenant (optional)</FieldLabel>
                    <Input
                      id="temporal-tenant"
                      placeholder="tue_living_lab"
                      value={temporalTenant}
                      onChange={(e) => setTemporalTenant(e.target.value)}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="temporal-entity-id">Entity URN</FieldLabel>
                    <Input
                      id="temporal-entity-id"
                      placeholder="urn:ngsi-ld:Building:001"
                      value={temporalEntityId}
                      onChange={(e) => setTemporalEntityId(e.target.value)}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="temporal-attribute">Attribute Name</FieldLabel>
                    <Input
                      id="temporal-attribute"
                      placeholder="activePower"
                      value={temporalAttribute}
                      onChange={(e) => setTemporalAttribute(e.target.value)}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="temporal-start">Start Timestamp (ISO-8601)</FieldLabel>
                    <Input
                      id="temporal-start"
                      value={temporalStartDate}
                      onChange={(e) => setTemporalStartDate(e.target.value)}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="temporal-end">End Timestamp (ISO-8601)</FieldLabel>
                    <Input
                      id="temporal-end"
                      value={temporalEndDate}
                      onChange={(e) => setTemporalEndDate(e.target.value)}
                    />
                  </Field>
                </div>

                <Button
                  type="button"
                  onClick={() => void handleQueryTemporal()}
                  disabled={
                    queryingTemporal ||
                    !temporalEntityId.trim() ||
                    !temporalAttribute.trim()
                  }
                >
                  <Search size={14} className="mr-1.5" aria-hidden="true" />
                  {queryingTemporal ? 'Querying Broker…' : 'Query Temporal Telemetry'}
                </Button>

                {temporalError && (
                  <Alert variant="danger">
                    <AlertTitle>Temporal query failed</AlertTitle>
                    <AlertDescription>{temporalError}</AlertDescription>
                  </Alert>
                )}
              </CardContent>
            </Card>

            {temporalResult && (
              <div className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <CardStat
                    label="Observations"
                    value={String(temporalResult.point_count)}
                  />
                  <CardStat
                    label="Mean"
                    value={temporalStats ? temporalStats.mean.toFixed(2) : '—'}
                  />
                  <CardStat
                    label="Minimum"
                    value={temporalStats ? temporalStats.min.toFixed(2) : '—'}
                  />
                  <CardStat
                    label="Maximum"
                    value={temporalStats ? temporalStats.max.toFixed(2) : '—'}
                  />
                </div>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">
                      Retrieved Points — {temporalResult.entity_id} · {temporalResult.attribute}
                    </CardTitle>
                    <CardDescription>
                      Broker: {temporalResult.broker_url}
                      {temporalResult.start && temporalResult.end
                        ? ` · Window: ${temporalResult.start} → ${temporalResult.end}`
                        : ''}
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    {temporalResult.points.length === 0 ? (
                      <EmptyState
                        icon={<Database size={18} />}
                        title="No observations in time window"
                        description="The Context Broker returned zero data points for this entity attribute and range."
                      />
                    ) : (
                      <div className="max-h-96 overflow-auto">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>#</TableHead>
                              <TableHead>Observed At (ISO-8601)</TableHead>
                              <TableHead className="text-right">Value</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {temporalResult.points.slice(0, 200).map((point, index) => (
                              <TableRow key={`${point.timestamp}-${index}`}>
                                <TableCell className="text-numeric">{index + 1}</TableCell>
                                <TableCell className="font-mono text-xs">
                                  {point.timestamp}
                                </TableCell>
                                <TableCell className="text-right text-numeric">
                                  {point.value.toFixed(4)}
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </div>
                    )}
                  </CardContent>
                </Card>
              </div>
            )}
          </TabsContent>
        </Tabs>
      </div>
    </DashboardPageShell>
  )
}
