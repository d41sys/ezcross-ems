import { type Metadata } from 'next'
import { EnvironmentsClient } from '@/components/dashboard/environments-client'

export const metadata: Metadata = {
  title: 'Environments | DigiRES',
}

export default function EnvironmentsPage() {
  return <EnvironmentsClient />
}
