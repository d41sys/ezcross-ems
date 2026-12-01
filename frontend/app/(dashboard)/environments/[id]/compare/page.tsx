import { type Metadata } from 'next'
import { EnvironmentCompareClient } from '@/components/charts/environment-compare-client'

interface ComparePageProps {
  params: Promise<{ id: string }>
}

export const metadata: Metadata = {
  title: 'Compare experiments | DigiRES',
  description:
    'Compare optimization experiment results side by side for an energy environment.',
}

export default async function ComparePage({ params }: ComparePageProps) {
  const { id } = await params
  return <EnvironmentCompareClient envId={Number(id)} />
}
