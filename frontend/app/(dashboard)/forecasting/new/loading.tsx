import { DashboardPageShell } from '@/components/layout'
import { PlaygroundLoading } from '@/components/forecasting/playground-loading'

export default function Loading() {
  return (
    <DashboardPageShell>
      <PlaygroundLoading />
    </DashboardPageShell>
  )
}
