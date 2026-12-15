import { type Metadata } from 'next'

import { AnalyticsStudioWorkbench } from '@/components/analytics/analytics-studio-workbench'

export const metadata: Metadata = {
  title: 'Research Analytics Studio | DigiRES',
  description:
    'Run time-resolved Scope 2 & 24/7 CFE carbon accounting, ASTM rainflow battery degradation & LCOS, 2D PV×BESS capacity sweeps, conformal day-ahead price forecasting, IPMVP M&V, and OpenADR 3.0 DR settlement.',
}

export default function AnalyticsStudioPage() {
  return <AnalyticsStudioWorkbench />
}
