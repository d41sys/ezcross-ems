import { FormLoadingShell } from '@/components/layout'

/** Mirrors the playground: back header, the run rail and the configuration sections. */
export default function Loading() {
  return <FormLoadingShell label="Opening the playground" back={{ href: '/forecasting', label: 'Forecasting' }} />
}
