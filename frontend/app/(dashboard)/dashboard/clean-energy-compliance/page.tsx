import { Suspense } from 'react'
import type { Metadata } from 'next'

import { CleanEnergyComplianceLoading } from '@/components/clean-energy-compliance/clean-energy-compliance-loading'
import { CleanEnergyComplianceWorkbench } from '@/components/clean-energy-compliance/clean-energy-compliance-workbench'

export const metadata: Metadata = {
  title: 'EU Clean-Energy Compliance Studio | DigiRES',
  description:
    'EPBD 2024/1275 SRI & retrofit planner, 24/7 hourly GoO/CFE matching, and EFET PPA / EU EMD Two-Way CfD hedge risk analysis.',
}

export default function CleanEnergyCompliancePage() {
  return (
    <Suspense fallback={<CleanEnergyComplianceLoading />}>
      <CleanEnergyComplianceWorkbench />
    </Suspense>
  )
}
