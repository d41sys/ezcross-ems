export * from '@/lib/api/core'
export * from '@/lib/api/sse'
export * from '@/lib/api/agent'
export * from '@/lib/api/baseline-delta'
export * from '@/lib/api/environments'
export * from '@/lib/api/comparisons'
export * from '@/lib/api/workspaces'
export * from '@/lib/api/library'
export * from '@/lib/api/config'
export * from '@/lib/api/auth'
export * from '@/lib/api/experiments'
export * from '@/lib/api/integrations'
export * from '@/lib/api/notifications'
export * from '@/lib/api/alerts'
export * from '@/lib/api/flexibility'
export * from '@/lib/api/forecast-tasks'
export * from '@/lib/api/market-prices'
export * from '@/lib/api/ngsi-ld'
export * from '@/lib/api/champion-challenger'
export * from '@/lib/api/portfolio-reports'
export * from '@/lib/api/grid-congestion'
export * from '@/lib/api/forecast-verification'
export * from '@/lib/api/conformal-calibration'
export * from '@/lib/api/site-map'
export {
  getDatasets,
  getDataset,
  getDatasetPreview,
  uploadDataset,
  deleteDataset,
  downloadDataset,
  getDatasetQuality,
  checkDatasetQuality,
} from '@/lib/api/datasets'
export type {
  Dataset,
  DatasetPreview,
  FileType,
  DataQualityGrade,
  DataQualitySeverity,
  DataQualityIssue,
  ColumnQuality,
  DatasetQualityCheckInput,
  DatasetQualityReport,
} from '@/lib/api/datasets'
export * from '@/lib/api/tariffs'
export * from '@/lib/api/research-analytics'
export * from '@/lib/api/district-planning'
export * from '@/lib/api/dispatch-studies'
export * from '@/lib/api/multi-energy'
export * from '@/lib/api/dro-dispatch'
export * from '@/lib/api/network-flex'
export * from '@/lib/api/study-pipelines'
export * from '@/lib/api/ancillary-markets'
export * from '@/lib/api/market-compliance'
export * from '@/lib/api/asset-diagnostics'
export * from '@/lib/api/clean-energy-compliance'
export * from '@/lib/api/p2x-hydrogen'
export * from '@/lib/api/thermal-systems'
export * from '@/lib/api/grid-code-vvo'
export * from '@/lib/api/community-markets'
export * from '@/lib/api/dso-deferral'
export * from '@/lib/api/system-adequacy'
export * from '@/lib/api/stochastic-stability'
export * from '@/lib/api/ci-flexibility'
export * from '@/lib/api/industrial-municipal'
export * from '@/lib/api/renewable-thermal-hubs'
export * from '@/lib/api/transport-hubs'
export * from '@/lib/api/heavy-industry-offshore'
export * from '@/lib/api/agri-bipv-desalination'
export * from '@/lib/api/ev-depot'

// Explicit disambiguation for helper type names shared across domain modules
export type { SiteValidationIssue } from '@/lib/api/study-pipelines'
export type { EnvironmentHydrationInfo } from '@/lib/api/asset-diagnostics'
export type { HydratedEnvironmentInfo } from '@/lib/api/p2x-hydrogen'
export type { TariffType } from '@/lib/api/tariffs'
export type { EnvironmentHydrationMetadata } from '@/lib/api/grid-code-vvo'
