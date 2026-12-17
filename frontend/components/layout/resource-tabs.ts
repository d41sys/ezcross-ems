import {
  BellWorkbenchIcon,
  BoltWorkbenchIcon,
  BuildingEnvIcon,
  CommunityEnvIcon,
  CompareRunsIcon,
  DatasetsIcon,
  DocumentsIcon,
  DriversChartIcon,
  EvChargerWorkbenchIcon,
  ForecastingAlgorithmsIcon,
  HeatPumpWorkbenchIcon,
  MicrogridEnvIcon,
  MonitoringWorkbenchIcon,
  OptimizationAlgorithmsIcon,
  SunWorkbenchIcon,
  UsageMeterIcon,
  type WorkbenchIcon,
} from '@/components/ui'
import { RESOURCE_PATHS, type ResourceId } from '@/stores/environment-tabs-store'

export type { ResourceId }

/** Where each resource's tab lives; link here from anywhere to open (or return to) it. */
export const RESOURCE_HREF = RESOURCE_PATHS

export interface ResourceEntry {
  id: ResourceId
  label: string
  href: string
  icon: WorkbenchIcon
}

/** Library resources offered at the top of the tab launcher. */
export const RESOURCES: ResourceEntry[] = [
  { id: 'datasets', label: 'Datasets', href: RESOURCE_PATHS.datasets, icon: DatasetsIcon },
  { id: 'documents', label: 'Documents', href: RESOURCE_PATHS.documents, icon: DocumentsIcon },
  { id: 'forecasting-algorithms', label: 'Forecasting algorithms', href: RESOURCE_PATHS['forecasting-algorithms'], icon: ForecastingAlgorithmsIcon },
  { id: 'optimization-algorithms', label: 'Optimization algorithms', href: RESOURCE_PATHS['optimization-algorithms'], icon: OptimizationAlgorithmsIcon },
]

/** Core planning & analysis tools offered in the tab launcher. */
export const PLANNING_RESOURCES: ResourceEntry[] = [
  { id: 'tariffs', label: 'Structured tariffs', href: RESOURCE_PATHS.tariffs, icon: UsageMeterIcon },
  { id: 'market-prices', label: 'Market prices', href: RESOURCE_PATHS['market-prices'], icon: ForecastingAlgorithmsIcon },
  { id: 'alerts', label: 'Alerts & data quality', href: RESOURCE_PATHS.alerts, icon: BellWorkbenchIcon },
  { id: 'portfolio', label: 'Portfolio & reports', href: RESOURCE_PATHS.portfolio, icon: DriversChartIcon },
  { id: 'analytics-studio', label: 'Analytics workbench', href: RESOURCE_PATHS['analytics-studio'], icon: DriversChartIcon },
  { id: 'study-pipeline', label: 'Study pipeline', href: RESOURCE_PATHS['study-pipeline'], icon: CompareRunsIcon },
  { id: 'district-planning', label: 'District planning', href: RESOURCE_PATHS['district-planning'], icon: CommunityEnvIcon },
  { id: 'integrations', label: 'Integrations', href: RESOURCE_PATHS.integrations, icon: MonitoringWorkbenchIcon },
]

/** Research studios addressable via ⌘K that also open as top-bar tabs. */
export const STUDIO_RESOURCES: ResourceEntry[] = [
  { id: 'baseline-delta', label: 'Baseline-delta & grid limits', href: RESOURCE_PATHS['baseline-delta'], icon: CompareRunsIcon },
  { id: 'flexibility', label: 'Flexibility regions', href: RESOURCE_PATHS.flexibility, icon: BoltWorkbenchIcon },
  { id: 'rolling-horizon', label: 'Rolling-horizon dispatch', href: RESOURCE_PATHS['rolling-horizon'], icon: OptimizationAlgorithmsIcon },
  { id: 'forecasting-leaderboard', label: 'Forecasting leaderboard', href: RESOURCE_PATHS['forecasting-leaderboard'], icon: ForecastingAlgorithmsIcon },
  { id: 'forecast-verification', label: 'Forecast verification', href: RESOURCE_PATHS['forecast-verification'], icon: DriversChartIcon },
  { id: 'conformal-calibration', label: 'Conformal calibration', href: RESOURCE_PATHS['conformal-calibration'], icon: DriversChartIcon },
  { id: 'dro-dispatch', label: 'Wasserstein DRO dispatch', href: RESOURCE_PATHS['dro-dispatch'], icon: OptimizationAlgorithmsIcon },
  { id: 'network-flex', label: 'Network-aware ADMM', href: RESOURCE_PATHS['network-flex'], icon: MicrogridEnvIcon },
  { id: 'multi-energy', label: 'Multi-energy district', href: RESOURCE_PATHS['multi-energy'], icon: HeatPumpWorkbenchIcon },
  { id: 'ev-depot', label: 'EV fleet depot', href: RESOURCE_PATHS['ev-depot'], icon: EvChargerWorkbenchIcon },
  { id: 'grid-congestion', label: 'Grid congestion', href: RESOURCE_PATHS['grid-congestion'], icon: MicrogridEnvIcon },
  { id: 'ancillary-markets', label: 'Ancillary markets', href: RESOURCE_PATHS['ancillary-markets'], icon: BoltWorkbenchIcon },
  { id: 'market-compliance', label: 'Market compliance', href: RESOURCE_PATHS['market-compliance'], icon: MonitoringWorkbenchIcon },
  { id: 'clean-energy-compliance', label: 'Clean-energy compliance', href: RESOURCE_PATHS['clean-energy-compliance'], icon: MonitoringWorkbenchIcon },
  { id: 'asset-diagnostics', label: 'Asset diagnostics', href: RESOURCE_PATHS['asset-diagnostics'], icon: MonitoringWorkbenchIcon },
  { id: 'ngsi-ld', label: 'NGSI-LD interoperability', href: RESOURCE_PATHS['ngsi-ld'], icon: MonitoringWorkbenchIcon },
  { id: 'p2x-hydrogen', label: 'P2X & hydrogen', href: RESOURCE_PATHS['p2x-hydrogen'], icon: HeatPumpWorkbenchIcon },
  { id: 'thermal-systems', label: 'Thermal & WKO systems', href: RESOURCE_PATHS['thermal-systems'], icon: HeatPumpWorkbenchIcon },
  { id: 'grid-code-vvo', label: 'Grid code & VVO', href: RESOURCE_PATHS['grid-code-vvo'], icon: MicrogridEnvIcon },
  { id: 'community-markets', label: 'Community markets', href: RESOURCE_PATHS['community-markets'], icon: CommunityEnvIcon },
  { id: 'dso-deferral', label: 'DSO deferral & DLR', href: RESOURCE_PATHS['dso-deferral'], icon: MicrogridEnvIcon },
  { id: 'system-adequacy', label: 'System adequacy', href: RESOURCE_PATHS['system-adequacy'], icon: MonitoringWorkbenchIcon },
  { id: 'stochastic-stability', label: 'Stochastic & stability', href: RESOURCE_PATHS['stochastic-stability'], icon: OptimizationAlgorithmsIcon },
  { id: 'ci-flexibility', label: 'C&I flexibility', href: RESOURCE_PATHS['ci-flexibility'], icon: BuildingEnvIcon },
  { id: 'industrial-municipal', label: 'Industrial & municipal', href: RESOURCE_PATHS['industrial-municipal'], icon: BuildingEnvIcon },
  { id: 'renewable-thermal-hubs', label: 'Renewable thermal hubs', href: RESOURCE_PATHS['renewable-thermal-hubs'], icon: HeatPumpWorkbenchIcon },
  { id: 'transport-hubs', label: 'Transport hubs', href: RESOURCE_PATHS['transport-hubs'], icon: EvChargerWorkbenchIcon },
  { id: 'heavy-industry-offshore', label: 'Heavy industry & offshore', href: RESOURCE_PATHS['heavy-industry-offshore'], icon: CommunityEnvIcon },
  { id: 'agri-bipv-desalination', label: 'Agri, BIPV & desalination', href: RESOURCE_PATHS['agri-bipv-desalination'], icon: SunWorkbenchIcon },
]

const ALL_RESOURCES: ResourceEntry[] = [...RESOURCES, ...PLANNING_RESOURCES, ...STUDIO_RESOURCES]

export function resourceEntry(id: ResourceId): ResourceEntry {
  return ALL_RESOURCES.find((resource) => resource.id === id)!
}
