import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonTable } from '@/components/ui'

const STATS = ['Total runs', 'Completed', 'In progress', 'Failed'].map((label) => ({ label, value: '' }))

export default function Loading() {
  return (
    <DashboardPageShell aria-busy="true">
      <PageHeader loading stats={STATS} />
      <SkeletonTable rows={5} columns={6} />
    </DashboardPageShell>
  )
}
