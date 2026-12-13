import { type Metadata } from 'next'

import { GridCongestionWorkbench } from '@/components/grid-congestion/grid-congestion-workbench'

export const metadata: Metadata = {
  title: 'Grid Congestion Workbench | DigiRES',
  description:
    'European grid congestion screening, radial feeder Volt-Var hosting capacity, GOPACS IDCONS & ATR85 non-firm contracts, and hybrid PV+Wind+BESS cable pooling.',
}

export default function GridCongestionPage() {
  return <GridCongestionWorkbench />
}
