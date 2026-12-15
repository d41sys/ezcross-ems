import type { Metadata } from 'next'
import { CiFlexibilityWorkbench } from '@/components/ci-flexibility/ci-flexibility-workbench'

export const metadata: Metadata = {
  title: 'C&I Flexibility',
  description:
    'Industrial batch DAG demand response, HACCP cold-chain refrigeration, data center waste-heat recovery, and chiller thermal storage.',
}

export default function CiFlexibilityPage() {
  return <CiFlexibilityWorkbench />
}
