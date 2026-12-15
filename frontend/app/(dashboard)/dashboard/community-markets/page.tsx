import { type Metadata } from 'next'

import { CommunityMarketsWorkbench } from '@/components/community-markets/community-markets-workbench'

export const metadata: Metadata = {
  title: 'Community Markets | DigiRES',
  description:
    'LEC peer-to-peer double auction clearing and network tariff fairness with exact Shapley, least-core, and nucleolus equity benchmarking.',
}

export default function CommunityMarketsPage() {
  return <CommunityMarketsWorkbench />
}
