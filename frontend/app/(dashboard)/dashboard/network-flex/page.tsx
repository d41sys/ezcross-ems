import { type Metadata } from 'next'

import { NetworkFlexWorkbench } from '@/components/network-flex/network-flex-workbench'

export const metadata: Metadata = {
  title: 'Network-aware ADMM & P-Q FOR | DigiRES',
  description:
    'Privacy-preserving LinDistFlow ADMM LEC coordination and TSO-DSO P-Q Feasible Operating Region workbench.',
}

export default function NetworkFlexPage() {
  return <NetworkFlexWorkbench />
}
