import type { Metadata } from 'next'

import { DsoDeferralWorkbench } from '@/components/dso-deferral/dso-deferral-workbench'

export const metadata: Metadata = {
  title: 'DSO Deferral & DLR | DigiRES',
  description:
    'IEC 60076-7 N-1 substation CapEx deferral, IEEE Std 738 Dynamic Line Rating (DLR), and IEEE 519 harmonics / APF studio.',
}

export default function DsoDeferralPage() {
  return <DsoDeferralWorkbench />
}
