'use client'

import { useSession } from 'next-auth/react'
import { DashboardPageShell } from '@/components/layout'
import { PageHeader } from '@/components/ui'
import { LibraryClient } from '@/components/library/library-client'

export default function LibraryPage() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  return (
    <DashboardPageShell
      header={
        <PageHeader
          eyebrow="Workspace resources"
          title="Library"
          description="Workspace-wide resources: simulations, datasets, and reference documents."
        />
      }
    >
      <LibraryClient token={token} />
    </DashboardPageShell>
  )
}
