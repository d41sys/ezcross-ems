import { type Metadata } from 'next'
import { DashboardClient } from '@/components/dashboard/dashboard-client'

export const metadata: Metadata = {
  title: 'Dashboard | DigiRES',
  description:
    'Overview of your energy environments, recent experiments, and quick-start actions.',
}

export default function DashboardPage() {
  return <DashboardClient />
}
