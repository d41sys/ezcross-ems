import { BookText, ChartSpline, Database, Workflow, type LucideIcon } from 'lucide-react'
import { RESOURCE_PATHS, type ResourceId } from '@/stores/environment-tabs-store'

export type { ResourceId }

/** Where each resource's tab lives; link here from anywhere to open (or return to) it. */
export const RESOURCE_HREF = RESOURCE_PATHS

export interface ResourceEntry {
  id: ResourceId
  label: string
  href: string
  icon: LucideIcon
}

/** The resources the launcher offers, in the order it lists them. */
export const RESOURCES: ResourceEntry[] = [
  { id: 'datasets', label: 'Datasets', href: RESOURCE_PATHS.datasets, icon: Database },
  { id: 'documents', label: 'Documents', href: RESOURCE_PATHS.documents, icon: BookText },
  { id: 'forecasting-algorithms', label: 'Forecasting algorithms', href: RESOURCE_PATHS['forecasting-algorithms'], icon: ChartSpline },
  { id: 'optimization-algorithms', label: 'Optimization algorithms', href: RESOURCE_PATHS['optimization-algorithms'], icon: Workflow },
]

export function resourceEntry(id: ResourceId): ResourceEntry {
  return RESOURCES.find((resource) => resource.id === id)!
}
