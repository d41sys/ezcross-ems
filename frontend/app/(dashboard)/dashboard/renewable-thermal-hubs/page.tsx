import type { Metadata } from 'next'

import { RenewableThermalHubsWorkbench } from '@/components/renewable-thermal-hubs/renewable-thermal-hubs-workbench'

export const metadata: Metadata = {
  title: 'Renewable Thermal Hubs | DigiRES',
  description:
    'Planning and dispatch studio for solar thermal PTES, deep geothermal ORC districts, WtE/biomass CHP hubs, and horticultural greenhouse multi-energy hubs.',
}

export default function RenewableThermalHubsPage() {
  return <RenewableThermalHubsWorkbench />
}
