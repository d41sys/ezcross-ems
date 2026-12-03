import type { Metadata } from 'next'
import { DashboardPageShell } from '@/components/layout'
import { DocumentPage } from '@/components/docs/document-page'
import { isDocTab } from '@/components/docs/content'

export const metadata: Metadata = {
  title: 'Documents | DigiRES',
  description: 'Design-system guidance, page composition rules and the EU AI Act compliance reference.',
}

export default async function DocumentsPage({ searchParams }: { searchParams: Promise<{ tab?: string | string[] }> }) {
  const { tab } = await searchParams

  return (
    <DashboardPageShell>
      <DocumentPage initialTab={isDocTab(tab) ? tab : undefined} />
    </DashboardPageShell>
  )
}
