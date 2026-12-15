import { type Metadata } from 'next'
import { DroDispatchWorkbench } from '@/components/dro-dispatch/dro-dispatch-workbench'

export const metadata: Metadata = {
  title: 'Wasserstein DRO Dispatch | DigiRES',
  description:
    'Type-1 Wasserstein distributionally robust day-ahead and BESS dispatch against empirical SAA, deterministic P50, and out-of-sample distributional-shift stress.',
}

export default function DroDispatchPage() {
  return <DroDispatchWorkbench />
}
