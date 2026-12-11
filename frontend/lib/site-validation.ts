/**
 * Pure site-model validation engine for the DigiRES / ezcross-ems workbench UI.
 *
 * Implements the canonical rule catalog defined in
 * `spec/site-validation-cases/README.md` with zero external runtime dependencies.
 */

export type ValidationSeverity = 'error' | 'warning'

export type ValidationIssueCode =
  | 'DUPLICATE_ASSET_ID'
  | 'INVALID_ASSET_TYPE'
  | 'INVALID_CAPACITY'
  | 'INVALID_EFFICIENCY'
  | 'CONFLICTING_SOC_BOUNDS'
  | 'DANGLING_CONNECTION'
  | 'SELF_LOOP_CONNECTION'
  | 'DUPLICATE_CONNECTION'
  | 'CARRIER_MISMATCH'
  | 'MISSING_ELECTRIC_SUPPLY'
  | 'MISSING_HEAT_SUPPLY'
  | 'CONFLICTING_ZERO_EXPORT_PV'

export type CanonicalAssetType =
  | 'SOLAR_PV'
  | 'SOLAR_THERMAL'
  | 'BATTERY'
  | 'EV_CHARGER'
  | 'HEAT_PUMP'
  | 'THERMAL_STORAGE'
  | 'BOILER'
  | 'CHP'
  | 'P2X'
  | 'GRID'
  | 'ELECTRICITY_DEMAND'
  | 'HEAT_DEMAND'
  | 'BUS'

export type EnergyCarrier = 'electricity' | 'heat'

export interface SiteAssetInput {
  id: string
  asset_type: string
  name?: string | null
  capacity_kw?: number | null
  storage_kwh?: number | null
  efficiency?: number | null
  cop?: number | null
  electric_efficiency?: number | null
  thermal_efficiency?: number | null
  min_soc?: number | null
  max_soc?: number | null
  initial_soc?: number | null
  curtailment_allowed?: boolean | null
  carrier?: string | null
}

export interface SiteConnectionInput {
  id?: string | null
  source_id: string
  target_id: string
  carrier: string
}

export interface SiteModelInput {
  id?: string | null
  grid_export_limit_kw?: number | null
  assets?: readonly SiteAssetInput[] | null
  connections?: readonly SiteConnectionInput[] | null
}

export interface SiteValidationIssue {
  code: ValidationIssueCode
  severity: ValidationSeverity
  target_id: string
  message: string
}

export interface SiteValidationResult {
  valid: boolean
  issues: SiteValidationIssue[]
}

export const CANONICAL_ASSET_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>([
  'SOLAR_PV',
  'SOLAR_THERMAL',
  'BATTERY',
  'EV_CHARGER',
  'HEAT_PUMP',
  'THERMAL_STORAGE',
  'BOILER',
  'CHP',
  'P2X',
  'GRID',
  'ELECTRICITY_DEMAND',
  'HEAT_DEMAND',
  'BUS',
])

export const VALID_CARRIERS: ReadonlySet<string> = new Set<EnergyCarrier>([
  'electricity',
  'heat',
])

const ASSET_CARRIERS: Readonly<Record<CanonicalAssetType, ReadonlySet<EnergyCarrier>>> = {
  SOLAR_PV: new Set<EnergyCarrier>(['electricity']),
  SOLAR_THERMAL: new Set<EnergyCarrier>(['heat']),
  BATTERY: new Set<EnergyCarrier>(['electricity']),
  EV_CHARGER: new Set<EnergyCarrier>(['electricity']),
  HEAT_PUMP: new Set<EnergyCarrier>(['electricity', 'heat']),
  THERMAL_STORAGE: new Set<EnergyCarrier>(['heat']),
  BOILER: new Set<EnergyCarrier>(['heat']),
  CHP: new Set<EnergyCarrier>(['electricity', 'heat']),
  P2X: new Set<EnergyCarrier>(['electricity', 'heat']),
  GRID: new Set<EnergyCarrier>(['electricity']),
  ELECTRICITY_DEMAND: new Set<EnergyCarrier>(['electricity']),
  HEAT_DEMAND: new Set<EnergyCarrier>(['heat']),
  BUS: new Set<EnergyCarrier>(['electricity', 'heat']),
}

const CAPACITY_REQUIRED_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>([
  'SOLAR_PV',
  'SOLAR_THERMAL',
  'BATTERY',
  'EV_CHARGER',
  'HEAT_PUMP',
  'THERMAL_STORAGE',
  'BOILER',
  'CHP',
  'P2X',
])

const STORAGE_REQUIRED_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>([
  'BATTERY',
  'THERMAL_STORAGE',
])

const ELECTRIC_LOAD_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>([
  'ELECTRICITY_DEMAND',
  'EV_CHARGER',
  'HEAT_PUMP',
])

const ELECTRIC_SUPPLY_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>([
  'GRID',
  'SOLAR_PV',
  'CHP',
  'BATTERY',
])

const HEAT_LOAD_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>(['HEAT_DEMAND'])

const HEAT_SUPPLY_TYPES: ReadonlySet<string> = new Set<CanonicalAssetType>([
  'HEAT_PUMP',
  'BOILER',
  'CHP',
  'SOLAR_THERMAL',
  'THERMAL_STORAGE',
])

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isCanonicalAssetType(value: unknown): value is CanonicalAssetType {
  return typeof value === 'string' && CANONICAL_ASSET_TYPES.has(value)
}

function isEnergyCarrier(value: unknown): value is EnergyCarrier {
  return typeof value === 'string' && VALID_CARRIERS.has(value)
}

function compareStrings(a: string, b: string): number {
  if (a < b) return -1
  if (a > b) return 1
  return 0
}

function supportedCarriers(asset: SiteAssetInput): ReadonlySet<EnergyCarrier> {
  if (asset.asset_type === 'BUS') {
    if (asset.carrier !== undefined && asset.carrier !== null) {
      if (isEnergyCarrier(asset.carrier)) {
        return new Set<EnergyCarrier>([asset.carrier])
      }
      return new Set<EnergyCarrier>()
    }
    return ASSET_CARRIERS.BUS
  }
  if (isCanonicalAssetType(asset.asset_type)) {
    return ASSET_CARRIERS[asset.asset_type]
  }
  return new Set<EnergyCarrier>()
}

function checkCapacity(
  asset: SiteAssetInput,
  assetType: CanonicalAssetType,
  assetId: string,
): SiteValidationIssue | null {
  const reasons: string[] = []
  const capacityKw = asset.capacity_kw
  if (CAPACITY_REQUIRED_TYPES.has(assetType)) {
    if (!isFiniteNumber(capacityKw) || capacityKw <= 0) {
      reasons.push('capacity_kw must be > 0')
    }
  } else if (capacityKw !== undefined && capacityKw !== null) {
    if (!isFiniteNumber(capacityKw) || capacityKw <= 0) {
      reasons.push('capacity_kw must be > 0')
    }
  }

  const storageKwh = asset.storage_kwh
  if (STORAGE_REQUIRED_TYPES.has(assetType)) {
    if (!isFiniteNumber(storageKwh) || storageKwh <= 0) {
      reasons.push('storage_kwh must be > 0')
    }
  } else if (storageKwh !== undefined && storageKwh !== null) {
    if (!isFiniteNumber(storageKwh) || storageKwh <= 0) {
      reasons.push('storage_kwh must be > 0')
    }
  }

  if (reasons.length === 0) return null
  return {
    code: 'INVALID_CAPACITY',
    severity: 'error',
    target_id: assetId,
    message: `Asset '${assetId}' has invalid capacity: ${reasons.join('; ')}`,
  }
}

function checkEfficiency(
  asset: SiteAssetInput,
  assetType: CanonicalAssetType,
  assetId: string,
): SiteValidationIssue | null {
  const reasons: string[] = []

  if (assetType === 'HEAT_PUMP') {
    const cop = asset.cop
    if (cop !== undefined && cop !== null && (!isFiniteNumber(cop) || cop <= 1 || cop > 8)) {
      reasons.push('HEAT_PUMP cop must be in (1, 8]')
    }
  } else if (assetType === 'CHP') {
    const eff = asset.efficiency
    if (eff !== undefined && eff !== null && (!isFiniteNumber(eff) || eff <= 0 || eff > 1)) {
      reasons.push('CHP efficiency must be in (0, 1]')
    }

    const elEff = asset.electric_efficiency
    const thEff = asset.thermal_efficiency
    const elValid = isFiniteNumber(elEff) && elEff > 0 && elEff <= 1
    const thValid = isFiniteNumber(thEff) && thEff > 0 && thEff <= 1
    if (elEff !== undefined && elEff !== null && !elValid) {
      reasons.push('CHP electric_efficiency must be in (0, 1]')
    }
    if (thEff !== undefined && thEff !== null && !thValid) {
      reasons.push('CHP thermal_efficiency must be in (0, 1]')
    }
    if (isFiniteNumber(elEff) && isFiniteNumber(thEff) && elValid && thValid && elEff + thEff > 1) {
      reasons.push('CHP electric_efficiency + thermal_efficiency must be <= 1')
    }
  } else {
    const eff = asset.efficiency
    if (eff !== undefined && eff !== null && (!isFiniteNumber(eff) || eff <= 0 || eff > 1)) {
      reasons.push('efficiency must be in (0, 1]')
    }
  }

  if (reasons.length === 0) return null
  return {
    code: 'INVALID_EFFICIENCY',
    severity: 'error',
    target_id: assetId,
    message: `Asset '${assetId}' has invalid efficiency: ${reasons.join('; ')}`,
  }
}

function checkSocBounds(asset: SiteAssetInput, assetId: string): SiteValidationIssue | null {
  const minSoc = asset.min_soc
  const maxSoc = asset.max_soc
  const initialSoc = asset.initial_soc
  const hasMin = minSoc !== undefined && minSoc !== null
  const hasMax = maxSoc !== undefined && maxSoc !== null
  const hasInit = initialSoc !== undefined && initialSoc !== null

  if (!hasMin && !hasMax && !hasInit) return null

  const reasons: string[] = []
  const minValid = !hasMin || (isFiniteNumber(minSoc) && minSoc >= 0 && minSoc <= 1)
  const maxValid = !hasMax || (isFiniteNumber(maxSoc) && maxSoc >= 0 && maxSoc <= 1)
  const initValid = !hasInit || (isFiniteNumber(initialSoc) && initialSoc >= 0 && initialSoc <= 1)

  if (!minValid) reasons.push('min_soc must be within [0, 1]')
  if (!maxValid) reasons.push('max_soc must be within [0, 1]')
  if (!initValid) reasons.push('initial_soc must be within [0, 1]')

  const effMin = hasMin && isFiniteNumber(minSoc) && minValid ? minSoc : 0
  const effMax = hasMax && isFiniteNumber(maxSoc) && maxValid ? maxSoc : 1

  if (minValid && maxValid && effMin > effMax) {
    reasons.push('min_soc must be <= max_soc')
  } else if (
    initValid &&
    hasInit &&
    isFiniteNumber(initialSoc) &&
    (initialSoc < effMin || initialSoc > effMax)
  ) {
    reasons.push('initial_soc must be within [min_soc, max_soc]')
  }

  if (reasons.length === 0) return null
  return {
    code: 'CONFLICTING_SOC_BOUNDS',
    severity: 'error',
    target_id: assetId,
    message: `Asset '${assetId}' has conflicting SoC bounds: ${reasons.join('; ')}`,
  }
}

export function validateSiteModel(site: SiteModelInput): SiteValidationResult {
  const siteId = typeof site.id === 'string' && site.id.length > 0 ? site.id : 'site'
  const assets = site.assets ?? []
  const connections = site.connections ?? []

  const issues: SiteValidationIssue[] = []
  const seenAssetIds = new Set<string>()
  const duplicateAssetIds = new Set<string>()
  const assetsById = new Map<string, SiteAssetInput>()

  let hasElectricLoad = false
  let hasElectricSupply = false
  let hasHeatLoad = false
  let hasHeatSupply = false
  let hasBattery = false
  const nonCurtailablePvIds: string[] = []

  for (const asset of assets) {
    const assetId = String(asset.id ?? '')
    if (seenAssetIds.has(assetId)) {
      if (!duplicateAssetIds.has(assetId)) {
        duplicateAssetIds.add(assetId)
        issues.push({
          code: 'DUPLICATE_ASSET_ID',
          severity: 'error',
          target_id: assetId,
          message: `Duplicate asset id '${assetId}'`,
        })
      }
      continue
    }

    seenAssetIds.add(assetId)
    assetsById.set(assetId, asset)

    if (!isCanonicalAssetType(asset.asset_type)) {
      issues.push({
        code: 'INVALID_ASSET_TYPE',
        severity: 'error',
        target_id: assetId,
        message: `Asset '${assetId}' has unsupported asset_type '${String(asset.asset_type)}'`,
      })
      continue
    }

    const assetType = asset.asset_type
    if (ELECTRIC_LOAD_TYPES.has(assetType)) hasElectricLoad = true
    if (ELECTRIC_SUPPLY_TYPES.has(assetType)) hasElectricSupply = true
    if (HEAT_LOAD_TYPES.has(assetType)) hasHeatLoad = true
    if (HEAT_SUPPLY_TYPES.has(assetType)) hasHeatSupply = true
    if (assetType === 'BATTERY') hasBattery = true
    if (assetType === 'SOLAR_PV' && asset.curtailment_allowed === false) {
      nonCurtailablePvIds.push(assetId)
    }

    const capIssue = checkCapacity(asset, assetType, assetId)
    if (capIssue !== null) issues.push(capIssue)

    const effIssue = checkEfficiency(asset, assetType, assetId)
    if (effIssue !== null) issues.push(effIssue)

    const socIssue = checkSocBounds(asset, assetId)
    if (socIssue !== null) issues.push(socIssue)
  }

  const seenConnections = new Set<string>()
  for (const conn of connections) {
    const sourceId = String(conn.source_id ?? '')
    const targetId = String(conn.target_id ?? '')
    const carrier = String(conn.carrier ?? '')
    const connId =
      typeof conn.id === 'string' && conn.id.length > 0
        ? conn.id
        : `${sourceId}->${targetId}:${carrier}`

    if (sourceId === targetId) {
      issues.push({
        code: 'SELF_LOOP_CONNECTION',
        severity: 'error',
        target_id: connId,
        message: `Connection '${connId}' connects asset '${sourceId}' to itself`,
      })
    }

    const sourceAsset = assetsById.get(sourceId)
    const targetAsset = assetsById.get(targetId)
    if (sourceAsset === undefined || targetAsset === undefined) {
      issues.push({
        code: 'DANGLING_CONNECTION',
        severity: 'error',
        target_id: connId,
        message: `Connection '${connId}' references missing asset(s): source='${sourceId}', target='${targetId}'`,
      })
    }

    const [firstId, secondId] =
      compareStrings(sourceId, targetId) <= 0 ? [sourceId, targetId] : [targetId, sourceId]
    const edgeKey = `${firstId}\0${secondId}\0${carrier}`
    if (seenConnections.has(edgeKey)) {
      issues.push({
        code: 'DUPLICATE_CONNECTION',
        severity: 'error',
        target_id: connId,
        message: `Duplicate connection '${connId}' between '${sourceId}' and '${targetId}' on carrier '${carrier}'`,
      })
    } else {
      seenConnections.add(edgeKey)
    }

    if (!isEnergyCarrier(carrier)) {
      issues.push({
        code: 'CARRIER_MISMATCH',
        severity: 'error',
        target_id: connId,
        message: `Connection '${connId}' uses unsupported carrier '${carrier}'`,
      })
    } else if (sourceAsset !== undefined && targetAsset !== undefined) {
      if (isCanonicalAssetType(sourceAsset.asset_type) && isCanonicalAssetType(targetAsset.asset_type)) {
        const srcCarriers = supportedCarriers(sourceAsset)
        const dstCarriers = supportedCarriers(targetAsset)
        if (!srcCarriers.has(carrier) || !dstCarriers.has(carrier)) {
          issues.push({
            code: 'CARRIER_MISMATCH',
            severity: 'error',
            target_id: connId,
            message: `Connection '${connId}' carrier '${carrier}' is incompatible with '${sourceId}' (${sourceAsset.asset_type}) and '${targetId}' (${targetAsset.asset_type})`,
          })
        }
      }
    }
  }

  if (hasElectricLoad && !hasElectricSupply) {
    issues.push({
      code: 'MISSING_ELECTRIC_SUPPLY',
      severity: 'error',
      target_id: siteId,
      message: `Site '${siteId}' has electrical demand without any electrical supply asset`,
    })
  }

  if (hasHeatLoad && !hasHeatSupply) {
    issues.push({
      code: 'MISSING_HEAT_SUPPLY',
      severity: 'error',
      target_id: siteId,
      message: `Site '${siteId}' has heat demand without any heat supply asset`,
    })
  }

  if (isFiniteNumber(site.grid_export_limit_kw) && site.grid_export_limit_kw === 0 && !hasBattery) {
    for (const pvId of nonCurtailablePvIds) {
      issues.push({
        code: 'CONFLICTING_ZERO_EXPORT_PV',
        severity: 'warning',
        target_id: pvId,
        message: `Zero-export site '${siteId}' has SOLAR_PV '${pvId}' with curtailment_allowed=false and no BATTERY storage`,
      })
    }
  }

  issues.sort(
    (a, b) =>
      compareStrings(a.code, b.code) ||
      compareStrings(a.target_id, b.target_id) ||
      compareStrings(a.severity, b.severity),
  )

  const valid = !issues.some((issue) => issue.severity === 'error')
  return { valid, issues }
}
