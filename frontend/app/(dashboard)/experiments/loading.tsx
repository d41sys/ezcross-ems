import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonTable } from '@/components/ui'

const STATS = ['Total experiments', 'Completed', 'In progress', 'Failed'].map((label) => ({ label, value: '' }))

export default function ExperimentsLoading() {
  return (
    <DashboardPageShell aria-busy="true">
      <PageHeader loading stats={STATS} />
      <SkeletonTable rows={6} columns={4} />
    </DashboardPageShell>
  )
}
