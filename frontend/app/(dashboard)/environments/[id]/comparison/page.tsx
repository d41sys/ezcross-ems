import { type Metadata } from 'next'
import { ComparisonClient } from '@/components/charts/comparison-client'

interface ComparisonPageProps {
  params: Promise<{ id: string }>
}

export const metadata: Metadata = {
  title: 'Algorithm Comparison | DigiRES',
  description:
    'Run and compare energy system algorithms across different configurations for an environment.',
}

export default async function ComparisonPage({ params }: ComparisonPageProps) {
  const { id } = await params
  return <ComparisonClient environmentId={Number(id)} />
}
