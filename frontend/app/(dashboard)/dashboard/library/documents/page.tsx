import type { Metadata } from 'next'
import { DocumentPage } from '@/components/docs/document-page'
import { isDocTab } from '@/components/docs/content'

export const metadata: Metadata = {
  title: 'Documents | DigiRES',
  description: 'Design-system guidance, page composition rules and the EU AI Act compliance reference.',
}

export default async function DocumentsPage({ searchParams }: { searchParams: Promise<{ tab?: string | string[] }> }) {
  const { tab } = await searchParams

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="w-full rounded-xl border border-(--border-default) bg-(--surface-bg) px-5 py-4 shadow-none">
        <DocumentPage initialTab={isDocTab(tab) ? tab : undefined} />
      </div>
    </div>
  )
}
