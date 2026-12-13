import { type Metadata } from 'next'
import { RollingHorizonWorkbench } from '@/components/dispatch-studies/rolling-horizon-workbench'

export const metadata: Metadata = {
  title: 'Rolling-Horizon Dispatch | DigiRES',
  description:
    'Two-stage DA to RT rolling-horizon dispatch, SIDC intraday re-dispatch attribution, and deterministic SHA-256 study manifests.',
}

export default function RollingHorizonPage() {
  return <RollingHorizonWorkbench />
}
