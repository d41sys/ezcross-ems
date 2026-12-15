import { type Metadata } from 'next'

import { MarketComplianceWorkbench } from '@/components/market-compliance/market-compliance-workbench'

export const metadata: Metadata = {
  title: 'Market Compliance | DigiRES',
  description:
    'EU Network Code on Demand Response (NC DR) CBL baseline-gaming auditor and 15-minute MTU SDAC/MARI/PICASSO settlement alignment workbench.',
}

export default function MarketCompliancePage() {
  return <MarketComplianceWorkbench />
}
