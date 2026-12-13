import { type Metadata } from 'next'

import { TransportHubsWorkbench } from '@/components/transport-hubs/transport-hubs-workbench'

export const metadata: Metadata = {
  title: 'Transport Hubs | DigiRES',
  description:
    'Optimize ISO/IEC/IEEE 80005 port cold-ironing OPS and FuelEU Maritime compliance, airport eGSE and electric aircraft turnaround microgrids, and EN 50163 rail regenerative braking wayside ESS.',
}

export default function TransportHubsPage() {
  return <TransportHubsWorkbench />
}
