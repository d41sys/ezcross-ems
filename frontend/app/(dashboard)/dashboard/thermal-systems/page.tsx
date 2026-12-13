import { type Metadata } from 'next'

import { ThermalSystemsWorkbench } from '@/components/thermal-systems/thermal-systems-workbench'

export const metadata: Metadata = {
  title: 'Thermal & WKO Studio | DigiRES',
  description:
    'EU EED CHP cogeneration, EN 14825 / NEN 7120 bivalent hybrid heat pumps, multi-node stratified TES, and Dutch WKO/ATES seasonal aquifer storage.',
}

export default function ThermalSystemsPage() {
  return <ThermalSystemsWorkbench />
}
