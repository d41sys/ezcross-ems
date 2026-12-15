import { type Metadata } from 'next'

import { IndustrialMunicipalWorkbench } from '@/components/industrial-municipal/industrial-municipal-workbench'

export const metadata: Metadata = {
  title: 'Industrial & Municipal Flex | DigiRES',
  description:
    'Co-optimize EU ETS/CBAM process-heat fuel switching, Ruths steam and compressed-air storage, municipal water pumping with WWTP biogas CHP, and EN 13201 street lighting with battery-swap cabinets.',
}

export default function IndustrialMunicipalPage() {
  return <IndustrialMunicipalWorkbench />
}
