import type { Metadata } from 'next'

import { AssetDiagnosticsWorkbench } from '@/components/asset-diagnostics/asset-diagnostics-workbench'

export const metadata: Metadata = {
  title: 'Asset Diagnostics & Commissioning | DigiRES',
  description:
    'Second-life BESS rack binning, electro-thermal TMS setpoint optimization, PV IEC 61724 fault diagnostics, and pre-simulation site commissioning validation.',
}

export default function AssetDiagnosticsPage() {
  return <AssetDiagnosticsWorkbench />
}
