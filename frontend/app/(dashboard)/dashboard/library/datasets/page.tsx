import type { Metadata } from 'next'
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
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <DatasetsPanel datasetId={datasetId} />
      </div>
    </div>
  )
}
