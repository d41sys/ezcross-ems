import { Suspense } from 'react'
import { type Metadata } from 'next'

import { PortfolioReportsLoading } from '@/components/portfolio/portfolio-reports-loading'
import { PortfolioReportsWorkbench } from '@/components/portfolio/portfolio-reports-workbench'

export const metadata: Metadata = {
  title: 'Portfolio & Study Reports | DigiRES',
  description:
    'Cross-environment workspace portfolio benchmark and executive/research study report builder.',
}

export default function PortfolioReportsPage() {
  return (
    <Suspense fallback={<PortfolioReportsLoading />}>
      <PortfolioReportsWorkbench />
    </Suspense>
  )
}
