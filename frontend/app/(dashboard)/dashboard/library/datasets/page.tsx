import type { Metadata } from 'next'
import { DashboardPageShell } from '@/components/layout'
import { DatasetsPanel } from '@/components/datasets/datasets-panel'

export const metadata: Metadata = {
  title: 'Datasets | DigiRES',
  description: 'Upload, preview and manage the workspace data files.',
}

export default async function DatasetsPage({
  searchParams,
}: {
  searchParams: Promise<{ datasetId?: string }>
}) {
  const { datasetId } = await searchParams
  return (
    <DashboardPageShell>
      <DatasetsPanel datasetId={datasetId} />
    </DashboardPageShell>
  )
}
