import type { Metadata } from 'next'

import { HeavyIndustryOffshoreWorkbench } from '@/components/heavy-industry-offshore/heavy-industry-offshore-workbench'

export const metadata: Metadata = {
  title: 'Heavy Industry & Offshore | DigiRES',
  description:
    'Co-optimize TMP pulp refiners and hybrid drying kilns, aluminum smelter and EAF interruptible demand response, and offshore wind-BESS-hydrogen hybrid export parks.',
}

export default function HeavyIndustryOffshorePage() {
  return <HeavyIndustryOffshoreWorkbench />
}
