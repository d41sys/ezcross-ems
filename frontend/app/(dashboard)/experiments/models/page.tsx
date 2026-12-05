import { type Metadata } from 'next'
import { FlaskConical } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import { PageHeader } from '@/components/ui'
import { ModelsClient } from './models-client'

export const metadata: Metadata = {
  title: 'Model comparison | DigiRES',
  description:
    'Compare forecasting model performance, review accuracy metrics, and identify the best model.',
}

export default function ModelsPage() {
  return (
    <DashboardPageShell>
      <PageHeader
        eyebrow="Analytics"
        icon={<FlaskConical aria-hidden="true" />}
        title="Model comparison"
        description="Compare forecasting model performance across all available models. Review metrics, accuracy trends, and identify the best model for your use case."
        back={{ href: '/experiments', label: 'Experiments' }}
      />
      <ModelsClient />
    </DashboardPageShell>
  )
}
